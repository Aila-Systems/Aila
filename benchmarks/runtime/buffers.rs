use std::env;
use std::hint::black_box;
use std::time::Instant;

fn reuse(work: i64, capacity: usize, seed: i64) -> i64 {
    let mut digest = seed;
    for _ in 0..work {
        let buffer = black_box(Vec::<u8>::with_capacity(capacity));
        digest += 1 + buffer.len() as i64;
    }
    digest
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    assert_eq!(args[1], "buffer-reuse");
    let work: i64 = args[2].parse().unwrap();
    let capacity: usize = args[3].parse().unwrap();
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!((1..=65_536).contains(&capacity));
    assert!((0..=65_535).contains(&seed));

    let warmup = reuse(work / 20 + 1, capacity, seed);
    let start = Instant::now();
    let digest = reuse(work, capacity, seed);
    let elapsed = start.elapsed();
    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={seed}");
    println!("digest={digest}");
    println!("warmup_digest={warmup}");
}
