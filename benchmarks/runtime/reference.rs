use std::env;
use std::hint::black_box;
use std::time::Instant;

fn step(value: i64) -> i64 {
    (value * 17 + 11) & 65535
}

fn nested(value: i64) -> i64 {
    step(step(value) + value)
}

fn recursive(value: i64, depth: i64) -> i64 {
    if depth == 0 {
        return value;
    }
    step(recursive(value + depth, depth - 1))
}

fn make_bytes(size: i64, seed: i64) -> Vec<u8> {
    let mut state = seed;
    (0..size)
        .map(|_| {
            state = step(state);
            (state / 256) as u8
        })
        .collect()
}

fn run_kernel(mode: &str, seed: i64, work: i64, size: i64, input: &[u8]) -> i64 {
    let mut state = seed;
    let mut total = 0;
    match mode {
        "loop-reduction" => {
            for _ in 0..work {
                state = (state * 17 + 11) & 65535;
                total += state;
            }
        }
        "branch" => {
            for _ in 0..work {
                state = (state * 17 + 11) & 65535;
                if state < size {
                    total += state;
                } else {
                    total -= state;
                }
            }
        }
        "i64-div-rem" => {
            for _ in 0..work {
                state = (state * 17 + 11) & 65535;
                total += state / size - state % size;
            }
        }
        "call-leaf" => {
            for _ in 0..work {
                state = step(state);
                total += state;
            }
        }
        "call-nested" => {
            for _ in 0..work {
                state = nested(state);
                total += state;
            }
        }
        "call-recursive" => {
            for _ in 0..work {
                state = recursive(state, state % 7 + 1);
                total += state;
            }
        }
        "bytes-scan" => {
            total = state;
            for _ in 0..work {
                for &byte in black_box(input) {
                    total += i64::from(byte);
                }
            }
            return total;
        }
        _ => panic!("unknown kernel {mode}"),
    }
    total + state
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let mode = &args[1];
    let work: i64 = args[2].parse().unwrap();
    let size: i64 = args[3].parse().unwrap();
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!((1..=65536).contains(&size));
    assert!((0..=65535).contains(&seed));
    let input = if mode == "bytes-scan" {
        make_bytes(size, seed)
    } else {
        Vec::new()
    };
    let input_digest = input.iter().fold(0i64, |digest, &byte| {
        (digest * 257 + i64::from(byte)) % 2147483647
    });
    let warmup = run_kernel(mode, seed, work / 20 + 1, size, &input);
    let start = Instant::now();
    let result = black_box(run_kernel(mode, seed, black_box(work), size, &input));
    let elapsed = start.elapsed();
    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={input_digest}");
    println!("digest={result}");
    println!("warmup_digest={warmup}");
}
