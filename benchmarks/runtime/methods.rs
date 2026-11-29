use std::env;
use std::hint::black_box;
use std::time::Instant;

trait Step {
    fn step(&self, value: i64) -> i64;
}

struct Forward;
struct Backward;

impl Step for Forward {
    fn step(&self, value: i64) -> i64 {
        value + 3
    }
}

impl Step for Backward {
    fn step(&self, value: i64) -> i64 {
        value - 5
    }
}

enum Operation<'a> {
    Known(&'a Forward),
    Mixed(&'a dyn Step, &'a dyn Step),
    Owned(bool),
}

fn owned_leaf(mut bytes: Vec<u8>, value: u8, rejected: bool) -> Result<i64, i64> {
    bytes.push(value);
    let actual = i64::from(black_box(&bytes)[0]);
    if rejected {
        Err(-actual - 1)
    } else {
        Ok(actual)
    }
}

impl Operation<'_> {
    fn sample(&self, work: i64, seed: i64) -> i64 {
        let mut result = seed;
        let mut state = seed;
        for _ in 0..work {
            state = (state * 17 + 11) % 65536;
            result += match *self {
                Self::Known(receiver) => black_box(receiver).step(state),
                Self::Mixed(left, right) => {
                    let receiver = if state < 32768 { left } else { right };
                    black_box(receiver).step(state)
                }
                Self::Owned(rejected) => {
                    let value = owned_leaf(black_box(Vec::with_capacity(1)), state as u8, rejected);
                    value.unwrap_or_else(|error| error)
                }
            };
        }
        result
    }
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let work: i64 = args[2].parse().unwrap();
    let size: usize = args[3].parse().unwrap();
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert_eq!(size, 1);
    assert!((0..=65535).contains(&seed));
    let (left, right) = (Forward, Backward);
    let operation = match args[1].as_str() {
        "call-method" | "call-virtual-single" | "call-interface-single" => Operation::Known(&left),
        "call-interface-mixed" => Operation::Mixed(&left, &right),
        "call-owned-ok" => Operation::Owned(false),
        "call-owned-error" => Operation::Owned(true),
        mode => panic!("unknown mode {mode}"),
    };

    let warmup = operation.sample(work / 20 + 1, seed);
    let start = Instant::now();
    let result = operation.sample(work, seed);
    let elapsed = start.elapsed();
    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={seed}");
    println!("digest={result}");
    println!("warmup_digest={warmup}");
}
