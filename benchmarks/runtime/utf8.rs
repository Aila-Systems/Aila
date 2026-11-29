use std::env;
use std::hint::black_box;
use std::str;
use std::time::Instant;

fn prepare(size: usize, seed: usize, invalid: bool) -> Vec<u8> {
    let mut input = Vec::with_capacity(size);
    let body_size = size - "終🚀".len();
    while input.len() + 10 <= body_size {
        input.push(b'A' + ((seed + input.len()) % 26) as u8);
        input.extend_from_slice("é€🙂".as_bytes());
    }
    while input.len() < body_size {
        input.push(b'A' + ((seed + input.len()) % 26) as u8);
    }
    input.extend_from_slice("終🚀".as_bytes());
    if invalid {
        input[size - 1] = 255;
    }
    input
}

fn digest(bytes: &[u8]) -> i64 {
    bytes.iter().fold(0, |result, &byte| {
        (result * 257 + i64::from(byte)) % 2147483647
    })
}

enum TextOperation<'a> {
    Validate(&'a [u8]),
    Walk(&'a str),
    Find(&'a str, &'static str),
}

impl TextOperation<'_> {
    fn sample(&self, work: i64, seed: i64) -> i64 {
        let mut result = seed;
        for _ in 0..work {
            result += match *self {
                Self::Validate(bytes) => str::from_utf8(black_box(bytes))
                    .map_or_else(|error| error.valid_up_to() as i64, |_| -1),
                Self::Walk(text) => black_box(text)
                    .chars()
                    .map(|c| i64::from(u32::from(c)))
                    .sum(),
                Self::Find(text, pattern) => black_box(text)
                    .find(black_box(pattern))
                    .map_or(-1, |index| index as i64),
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
    let seed: usize = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!((7..=65536).contains(&size));
    assert!(seed <= 65535);

    let invalid = args[1] == "utf8-validate-invalid";
    let bytes = prepare(size, seed, invalid);
    let operation = match args[1].as_str() {
        "utf8-validate-valid" | "utf8-validate-invalid" => TextOperation::Validate(&bytes),
        "utf8-walk" => TextOperation::Walk(str::from_utf8(&bytes).unwrap()),
        "utf8-find-tail" => TextOperation::Find(str::from_utf8(&bytes).unwrap(), "終🚀"),
        "utf8-find-miss" => TextOperation::Find(str::from_utf8(&bytes).unwrap(), "終🎯"),
        mode => panic!("unknown kernel {mode}"),
    };
    let mut input_digest = digest(&bytes);
    if let TextOperation::Find(_, pattern) = operation {
        input_digest = (input_digest * 257 + digest(pattern.as_bytes())) % 2147483647;
    }

    let warmup = operation.sample(work / 20 + 1, seed as i64);
    let start = Instant::now();
    let result = operation.sample(work, seed as i64);
    let elapsed = start.elapsed();
    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={input_digest}");
    println!("digest={result}");
    println!("warmup_digest={warmup}");
}
