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

fn grow_buffer(source: Vec<u8>, capacity: usize) -> Vec<u8> {
    let mut grown = Vec::with_capacity(capacity);
    grown.extend_from_slice(&source);
    grown
}

fn check_growth(input: &[u8]) {
    let size = input.len();
    let grown = grow_buffer(input.to_vec(), size * 2);
    assert_eq!(grown.capacity(), size * 2);
    assert_eq!(grown.as_slice(), input);
}

fn grow<const WRITTEN: bool>(work: i64, seed: i64, input: &[u8]) -> i64 {
    let mut digest = seed;
    let mut index = 0;
    let size = input.len();
    let replacement = input[0].wrapping_add(1);
    for _ in 0..work {
        let mut source = black_box(input.to_vec());
        if WRITTEN {
            source[0] = replacement;
        }
        let grown = black_box(grow_buffer(source, size * 2));
        digest += grown.len() as i64 + grown[index] as i64;
        index += 1;
        if index == size {
            index = 0;
        }
    }
    digest
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let work: i64 = args[2].parse().unwrap();
    let capacity: usize = args[3].parse().unwrap();
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!((1..=65_536).contains(&capacity));
    assert!((0..=65_535).contains(&seed));

    let (warmup, elapsed, digest) = match args[1].as_str() {
        "buffer-reuse" => {
            let warmup = reuse(work / 20 + 1, capacity, seed);
            let start = Instant::now();
            let digest = reuse(work, capacity, seed);
            (warmup, start.elapsed(), digest)
        }
        "buffer-grow" | "buffer-grow-written" => {
            let input: Vec<u8> = (0..capacity)
                .map(|index| (seed + index as i64 * 17) as u8)
                .collect();
            check_growth(&input);
            let (warmup, elapsed, digest) = if args[1] == "buffer-grow-written" {
                let warmup = grow::<true>(work / 20 + 1, seed, &input);
                let start = Instant::now();
                let digest = grow::<true>(work, seed, &input);
                (warmup, start.elapsed(), digest)
            } else {
                let warmup = grow::<false>(work / 20 + 1, seed, &input);
                let start = Instant::now();
                let digest = grow::<false>(work, seed, &input);
                (warmup, start.elapsed(), digest)
            };
            check_growth(&input);
            (warmup, elapsed, digest)
        }
        _ => panic!("unknown buffer benchmark"),
    };
    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={seed}");
    println!("digest={digest}");
    println!("warmup_digest={warmup}");
}
