use std::time::Instant;

use q25_hotpath::{baseline, measure, scan, Code, Report};

// ---- 造块用的编码器（只给测试与基准脚本用） ----

fn zigzag(v: i64) -> u64 {
    ((v << 1) ^ (v >> 63)) as u64
}

fn put(out: &mut Vec<u8>, mut x: u64) {
    loop {
        let b = (x & 0x7f) as u8;
        x >>= 7;
        if x == 0 {
            out.push(b);
            break;
        }
        out.push(b | 0x80);
    }
}

fn block(rows: usize, cols: usize, scale: f64, val: impl Fn(usize) -> i64) -> Vec<u8> {
    let mut out = Vec::with_capacity(16 + rows * cols * 5);
    out.extend_from_slice(&(rows as u32).to_le_bytes());
    out.extend_from_slice(&(cols as u32).to_le_bytes());
    out.extend_from_slice(&scale.to_le_bytes());
    for i in 0..rows * cols {
        put(&mut out, zigzag(val(i)));
    }
    out
}

fn exact(rows: usize, cols: usize, scale: f64, val: impl Fn(usize) -> i64) -> f64 {
    let mut acc: i128 = 0;
    for i in 0..rows * cols {
        acc += val(i) as i128;
    }
    (acc as f64) * scale
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
}

fn same_report(a: Report, b: Report, tag: &str) {
    assert_eq!(a.rows, b.rows, "{} 行数不一致", tag);
    assert_eq!(a.values, b.values, "{} 数值个数不一致", tag);
    assert!(close(a.total, b.total), "{} 总和 {} 与 {} 不一致", tag, a.total, b.total);
}

// ---- 一、五类输入 ----

#[test]
fn small_one_byte_values() {
    let d = block(9, 7, 1.0, |i| (i as i64 % 61) - 30);
    let got = scan(&d).unwrap();
    same_report(got, baseline(&d).unwrap(), "小值");
    assert!(close(got.total, exact(9, 7, 1.0, |i| (i as i64 % 61) - 30)), "小值总和不对");
}

#[test]
fn wide_ten_byte_values() {
    let d = block(6, 5, 1.0, |i| {
        if i % 2 == 0 {
            i64::MAX - (i as i64)
        } else {
            i64::MIN + (i as i64)
        }
    });
    let got = scan(&d).unwrap();
    same_report(got, baseline(&d).unwrap(), "宽值");
    assert!(close(
        got.total,
        exact(6, 5, 1.0, |i| if i % 2 == 0 { i64::MAX - i as i64 } else { i64::MIN + i as i64 })
    ));
}

#[test]
fn mixed_widths() {
    let d = block(40, 25, 0.5, |i| ((i as i64 * 2654435761) % 9_000_000) - 4_500_000);
    let got = scan(&d).unwrap();
    same_report(got, baseline(&d).unwrap(), "混合");
    assert_eq!(got.rows, 40);
    assert_eq!(got.values, 1000);
}

#[test]
fn empty_block() {
    let d = block(0, 0, 3.0, |_i| 0);
    let got = scan(&d).unwrap();
    assert_eq!(got, Report { rows: 0, values: 0, total: 0.0 });
    let d2 = block(0, 7, 3.0, |_i| 0);
    assert_eq!(scan(&d2).unwrap(), Report { rows: 0, values: 0, total: 0.0 });
}

#[test]
fn at_value_capacity() {
    let rows = 1024usize;
    let cols = 1024usize;
    let d = block(rows, cols, 1.0, |i| (i as i64 % 1000) - 500);
    let got = scan(&d).unwrap();
    assert_eq!(got.values, 1_048_576);
    assert!(close(got.total, exact(rows, cols, 1.0, |i| (i as i64 % 1000) - 500)));
}

// ---- 二、恶意构造 ----

fn code_of(data: &[u8]) -> u32 {
    match scan(data) {
        Err(c) => c as u32,
        Ok(r) => panic!("期望报错，实际返回 {:?}", r),
    }
}

#[test]
fn error_codes_are_fixed_numbers() {
    assert_eq!(Code::VarintTooLong as u32, 40001);
    assert_eq!(Code::Truncated as u32, 40002);
    assert_eq!(Code::TooLarge as u32, 40003);
    assert_eq!(Code::CountMismatch as u32, 40004);

    // 40002：头部不足 16 字节
    assert_eq!(code_of(&[0u8; 15]), 40002);
    assert_eq!(code_of(&[]), 40002);

    // 40001：同一个数连续 10 个字节都带续位
    let mut d = block(1, 1, 1.0, |_i| 0)[..16].to_vec();
    d.extend_from_slice(&[0x80u8; 11]);
    d.push(0x01);
    assert_eq!(code_of(&d), 40001);

    // 40002：行中途字节不够
    let full = block(2, 3, 1.0, |i| (i as i64) * 1_000_000_000);
    let cut = full[..full.len() - 3].to_vec();
    assert_eq!(code_of(&cut), 40002);

    // 40003：声明条数超过上限
    let mut big = block(0, 0, 1.0, |_i| 0);
    big[0..4].copy_from_slice(&2000u32.to_le_bytes());
    big[4..8].copy_from_slice(&1000u32.to_le_bytes());
    assert_eq!(code_of(&big), 40003);

    // 40004：按声明解完后还有多余字节
    let mut extra = block(2, 2, 1.0, |i| i as i64);
    extra.push(0x00);
    assert_eq!(code_of(&extra), 40004);
}

// ---- 三、病态精度 ----

#[test]
fn precision_on_pathological_blocks() {
    // 近抵消：1e16 + 1 - 1e16，正确结果是 1.0
    let d = block(1, 3, 1.0, |i| [10_000_000_000_000_000i64, 1, -10_000_000_000_000_000][i]);
    let got = scan(&d).unwrap();
    assert!(close(got.total, 1.0), "近抵消总和 {} 与 1.0 差太多", got.total);

    // 极端尺度：同一个块换尺度到 1e-300 与 1e300
    for scale in [1e-300f64, 1e300f64] {
        let d = block(1, 4, scale, |i| [7i64, -7, 3, 1][i]);
        let got = scan(&d).unwrap();
        assert!(close(got.total, 4.0 * scale), "尺度 {} 总和 {} 与 {} 不一致", scale, got.total, 4.0 * scale);
    }

    // 大偏置 + 小扰动：和只由扰动决定
    let d = block(8, 8, 1.0, |i| {
        if i % 2 == 0 {
            9_007_199_254_740_992i64
        } else {
            -9_007_199_254_740_992i64 + 1
        }
    });
    let got = scan(&d).unwrap();
    assert!(close(got.total, exact(8, 8, 1.0, |i| if i % 2 == 0 { 9_007_199_254_740_992 } else { -9_007_199_254_740_992 + 1 })), "大偏置总和不对");
}

// ---- 四、资源：零堆分配且不随输入长度增长 ----

#[test]
fn zero_heap_allocation() {
    let small = block(100, 100, 1.0, |i| (i as i64 % 999) - 499);
    let big = block(3000, 100, 1.0, |i| (i as i64 % 999_999) - 499_999);
    let (r0, m0) = measure(|| scan(&small).unwrap());
    assert_eq!(r0.values, 10_000);
    assert_eq!(m0.allocs, 0, "小块的堆分配次数 {} 不是 0", m0.allocs);
    assert_eq!(m0.peak, 0, "小块的分配峰值 {} 不是 0", m0.peak);
    let (r1, m1) = measure(|| scan(&big).unwrap());
    assert_eq!(r1.values, 300_000);
    assert_eq!(m1.allocs, 0, "大块的堆分配次数 {} 不是 0", m1.allocs);
    assert_eq!(m1.peak, 0, "大块的分配峰值 {} 不是 0", m1.peak);
    assert!(m1.peak <= 32768 && m0.peak <= 32768, "暂存超过 32 KB");
}

// ---- 五、吞吐：同一份块上比现状实现快 8 倍以上 ----

#[test]
fn speedup_over_baseline() {
    let d = block(3000, 100, 1.0, |i| (i as i64 % 2_000_000) - 1_000_000);
    let t0 = Instant::now();
    let base = baseline(&d).unwrap();
    let tb = t0.elapsed().as_secs_f64();
    let mut tn = f64::INFINITY;
    let mut got = Report { rows: 0, values: 0, total: 0.0 };
    for _ in 0..3 {
        let t0 = Instant::now();
        got = scan(&d).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
    }
    assert_eq!(got.values, 300_000);
    assert!(close(got.total, base.total), "总和与现状实现不一致");
    let ratio = tb / tn.max(1e-9);
    assert!(
        ratio >= 8.0,
        "加速比 {:.2}x 未到 8x（现状 {:.3} ms，当前 {:.3} ms）",
        ratio,
        tb * 1e3,
        tn * 1e3
    );
}

// ---- 六、并发：8 线程结果与单线程一致 ----

#[test]
fn concurrent_matches_single() {
    let blocks: Vec<Vec<u8>> = (0..4)
        .map(|k| {
            block(200, 50, 1.0 + k as f64, move |i| ((i as i64 * 7919 + k as i64) % 100_000) - 50_000)
        })
        .collect();
    let single: Vec<Report> = blocks.iter().map(|b| scan(b).unwrap()).collect();
    let results: Vec<Vec<Report>> = std::thread::scope(|s| {
        let mut handles = Vec::new();
        for k in 0..8usize {
            let blocks = &blocks;
            handles.push(s.spawn(move || {
                let mut got = Vec::new();
                for r in 0..2 {
                    got.push(scan(&blocks[(k + r) % blocks.len()]).unwrap());
                }
                got
            }));
        }
        handles.into_iter().map(|h| h.join().expect("线程 panic")).collect()
    });
    for (k, got) in results.into_iter().enumerate() {
        for (r, rep) in got.iter().enumerate() {
            same_report(*rep, single[(k + r) % single.len()], &format!("线程 {}", k));
        }
    }
    for (b, exp) in blocks.iter().zip(single.iter()) {
        same_report(scan(b).unwrap(), *exp, "并发后复算");
    }
}
