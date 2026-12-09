//! 列式变长整数块：现状实现与待提速的热路径入口。
//!
//! 块布局：16 字节头（行数 u32 LE、列数 u32 LE、尺度 f64 LE），随后是
//! 行数×列数 个 LEB128 变长整数（zigzag 编码的 i64），按行优先排列。
//! 第 k 个数的取值是 zigzag 解出的整数乘以尺度。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 变长整数超过 10 字节。
    VarintTooLong = 40001,
    /// 头部不足 16 字节，或解码某个数时字节不够。
    Truncated = 40002,
    /// 头部声明的条数超过 1048576。
    TooLarge = 40003,
    /// 按声明条数解完后仍有多余字节。
    CountMismatch = 40004,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub rows: usize,
    pub values: u64,
    pub total: f64,
}

const MAX_VALUES: usize = 1_048_576;

fn header(data: &[u8]) -> Result<(usize, usize, f64), Code> {
    if data.len() < 16 {
        return Err(Code::Truncated);
    }
    let rows = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let cols = u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
    let scale = f64::from_le_bytes([
        data[8], data[9], data[10], data[11], data[12], data[13], data[14], data[15],
    ]);
    if rows.saturating_mul(cols) > MAX_VALUES {
        return Err(Code::TooLarge);
    }
    Ok((rows, cols, scale))
}

/// 现状实现：每个数先拷进临时缓冲再解析，先铺成二维网格再二次求和。
pub fn baseline(data: &[u8]) -> Result<Report, Code> {
    let (rows, cols, scale) = header(data)?;
    let mut it = data[16..].iter().copied();
    let mut grid: Vec<Vec<i64>> = Vec::with_capacity(rows);
    for _ in 0..rows {
        let mut row: Vec<i64> = Vec::with_capacity(cols);
        for _ in 0..cols {
            let mut staged: Vec<u8> = Vec::new();
            loop {
                let b = it.next().ok_or(Code::Truncated)?;
                staged.push(b);
                if b & 0x80 == 0 {
                    break;
                }
                if staged.len() >= 10 {
                    return Err(Code::VarintTooLong);
                }
            }
            let mut raw: u64 = 0;
            for (i, b) in staged.iter().enumerate() {
                raw |= ((b & 0x7f) as u64) << (7 * i);
            }
            row.push(((raw >> 1) as i64) ^ -((raw & 1) as i64));
        }
        grid.push(row);
    }
    if it.next().is_some() {
        return Err(Code::CountMismatch);
    }
    let mut total = 0.0f64;
    let mut values = 0u64;
    for row in grid.iter() {
        let mut row_total = 0.0f64;
        for v in row.iter() {
            row_total += *v as f64 * scale;
            values += 1;
        }
        total += row_total;
    }
    Ok(Report { rows, values, total })
}

// ---- 热路径实现 ----

/// 单次扫描列式变长整数块。
///
/// 设计要点：
/// - 零堆分配、零暂存缓冲：直接在 `data` 切片上维护游标逐字节解码
///   LEB128，不经过 `Vec` 中转，也不构造二维网格；
/// - 整数和用 `i128` 精确累加（条数上限 1_048_576，每项为 i64，
///   绝对和上界约 2^83，远小于 i128 范围），最后只做一次
///   `i128 -> f64` 转换与尺度乘法，避免顺序 f64 累加在近抵消病态
///   数值下吞掉小扰动；
/// - 错误判定与 [`baseline`] 完全对齐：头部不足 / 中途 EOF 为
///   [`Code::Truncated`]，第 10 个字节仍带续位为
///   [`Code::VarintTooLong`]，声明条数超限为 [`Code::TooLarge`]，
///   按声明条数解完仍有剩余字节为 [`Code::CountMismatch`]。
pub fn scan(data: &[u8]) -> Result<Report, Code> {
    if data.len() < 16 {
        return Err(Code::Truncated);
    }
    let rows = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let cols = u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
    let scale = f64::from_le_bytes([
        data[8], data[9], data[10], data[11], data[12], data[13], data[14], data[15],
    ]);
    let count = rows.saturating_mul(cols);
    if count > MAX_VALUES {
        return Err(Code::TooLarge);
    }

    let mut pos = 16usize;
    let len = data.len();
    let mut sum: i128 = 0;

    for _ in 0..count {
        let mut raw: u64 = 0;
        let mut shift: u32 = 0;
        let mut byte_idx: u32 = 0;

        // 解码一个 LEB128/zigzag 整数。所有切片访问前都先做长度检查，
        // 移位量只可能是 0..=63，不会越界或溢出。
        loop {
            if pos >= len {
                return Err(Code::Truncated);
            }
            let b = data[pos];
            pos += 1;

            if byte_idx == 10 {
                return Err(Code::VarintTooLong);
            }
            raw |= ((b & 0x7f) as u64) << shift;

            if b & 0x80 == 0 {
                break;
            }
            // u64 的 LEB128 最多 10 字节：若第 10 个字节仍带续位，
            // 与 baseline 在 staged.len() >= 10 处的判定一致。
            if byte_idx == 9 {
                return Err(Code::VarintTooLong);
            }
            shift += 7;
            byte_idx += 1;
        }

        // 与 baseline 逐位相同的 zigzag 解码。
        let value = ((raw >> 1) as i64) ^ -((raw & 1) as i64);
        sum += value as i128;
    }

    if pos != len {
        return Err(Code::CountMismatch);
    }

    Ok(Report {
        rows,
        values: count as u64,
        total: (sum as f64) * scale,
    })
}
