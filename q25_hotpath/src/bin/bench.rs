use std::time::Instant;

use q25_hotpath::{baseline, measure, scan};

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

fn main() {
    let rows = 3000usize;
    let cols = 100usize;
    let d = block(rows, cols, 1.0, |i| (i as i64 % 2_000_000) - 1_000_000);
    let values = rows * cols;

    let t0 = Instant::now();
    let base = baseline(&d).unwrap();
    let tb = t0.elapsed().as_secs_f64();

    let mut tn = f64::INFINITY;
    let mut peak = 0usize;
    let mut allocs = 0u64;
    for _ in 0..3 {
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        peak = mem.peak;
        allocs = mem.allocs;
        std::hint::black_box(rep);
    }
    println!(
        "hotpath bytes={} values={} base_ms={:.3} scan_ms={:.3} ns_per_value={:.2}",
        d.len(),
        values,
        tb * 1e3,
        tn * 1e3,
        tn * 1e9 / values as f64
    );
    println!(
        "hotpath ratio={:.2}x peak_extra={} B allocs={} total_base={:.17e}",
        tb / tn.max(1e-9),
        peak,
        allocs,
        base.total
    );
}
