use std::env;
use std::hint::black_box;
use std::time::Instant;
mod byte_kernels;
mod memory;
use byte_kernels::{byte_kernel_mode, prepare_byte_input, run_byte_kernel};
use memory::{memory_digest, prepare_memory, run_memory};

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

fn byte_digest(input: &[u8]) -> i64 {
    input.iter().fold(0, |digest, &byte| {
        (digest * 257 + i64::from(byte)) % 2147483647
    })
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
    let bytes = byte_kernel_mode(mode);
    let input = if bytes != 0 {
        prepare_byte_input(size, seed, bytes == 1)
    } else if mode == "bytes-scan" {
        make_bytes(size, seed)
    } else {
        Vec::new()
    };
    let peer = if bytes >= 3 {
        prepare_byte_input(size, seed, bytes == 4)
    } else {
        Vec::new()
    };
    let use_memory = mode.starts_with("memory-");
    let updates_memory = mode.starts_with("memory-update-");
    let (initial_cells, offsets, input_digest) = if use_memory {
        prepare_memory(size as usize, seed)
    } else {
        let mut digest = byte_digest(&input);
        if bytes >= 3 {
            digest = (digest * 257 + byte_digest(&peer)) % 2147483647;
        }
        (Vec::new(), Vec::new(), digest)
    };
    let mut cells = initial_cells.clone();
    let warmup_work = work / 20 + 1;
    let mut warmup = if use_memory {
        run_memory(mode, seed, warmup_work, &mut cells, &offsets)
    } else if bytes != 0 {
        run_byte_kernel(bytes, &input, &peer, warmup_work, seed)
    } else {
        run_kernel(mode, seed, warmup_work, size, &input)
    };
    if updates_memory {
        warmup = warmup.wrapping_add(memory_digest(&cells));
        cells.copy_from_slice(&initial_cells);
    }
    let start = Instant::now();
    let mut result = if use_memory {
        black_box(run_memory(
            mode,
            seed,
            black_box(work),
            &mut cells,
            &offsets,
        ))
    } else if bytes != 0 {
        black_box(run_byte_kernel(bytes, &input, &peer, black_box(work), seed))
    } else {
        black_box(run_kernel(mode, seed, black_box(work), size, &input))
    };
    let elapsed = start.elapsed();
    if updates_memory {
        result = result.wrapping_add(memory_digest(&cells));
    }
    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={input_digest}");
    println!("digest={result}");
    println!("warmup_digest={warmup}");
}
