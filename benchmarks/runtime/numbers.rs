use std::{env, time::Instant};

macro_rules! int_op {
    (wrap, $left:expr, $right:expr, $checked:ident, $wrapping:ident) => {
        $left.$wrapping($right)
    };
    (check, $left:expr, $right:expr, $checked:ident, $wrapping:ident) => {
        $left.$checked($right).unwrap()
    };
}

macro_rules! integer {
    ($operation:expr, $work:expr, $seed:expr, $kind:ty, $overflow:ident) => {{
        let seed = $seed;
        let limit: $kind = <$kind>::MAX / 2;
        match $operation {
            "arithmetic" => {
                let step = (seed % 2 + 1) as $kind;
                let mut value = (seed % 31) as $kind;
                for _ in 0..$work {
                    value = int_op!($overflow, value, 2, checked_mul, wrapping_mul);
                    value = int_op!($overflow, value, step, checked_add, wrapping_add);
                    value = int_op!($overflow, value, 1, checked_sub, wrapping_sub);
                    if value >= limit {
                        value = int_op!($overflow, value, limit, checked_sub, wrapping_sub);
                    }
                }
                value as i64
            }
            "compare" => {
                let pivot = if <$kind>::MIN == 0 { limit } else { 0 };
                let up = (seed % 5 + 2) as $kind;
                let down = (seed % 7 + 3) as $kind;
                let mut value = pivot - (seed % 13 + 1) as $kind;
                let mut hits = 0i64;
                for _ in 0..$work {
                    if value < pivot {
                        value = int_op!($overflow, value, up, checked_add, wrapping_add);
                        hits += 1;
                    } else {
                        value = int_op!($overflow, value, down, checked_sub, wrapping_sub);
                    }
                }
                256 * hits + (value as i64 & 255)
            }
            "div" | "rem" => {
                let mut first = <$kind>::MAX - 95 + (seed % 64) as $kind;
                let mut divisor = (seed % 5 + 2) as $kind;
                if <$kind>::MIN != 0 {
                    if seed % 2 == 1 {
                        first = <$kind>::MIN + (seed % 64) as $kind;
                    }
                    if seed % 4 >= 2 {
                        divisor = 0 as $kind - divisor;
                    }
                }
                let past = first + 32;
                let mut input = first;
                let mut total = 0i64;
                // Select the operation outside the loop. Each row measures just one of them.
                macro_rules! run {
                    ($operator:tt) => {
                        for _ in 0..$work {
                            total += ((input $operator divisor) as i64) & 255;
                            input = int_op!($overflow, input, 1, checked_add, wrapping_add);
                            if input == past {
                                input = first;
                            }
                        }
                    };
                }
                if $operation == "div" {
                    run!(/);
                } else {
                    run!(%);
                }
                total
            }
            "convert" => {
                let first = if <$kind>::MIN != 0 && seed % 2 == 1 {
                    <$kind>::MIN as i64 + seed % 64
                } else {
                    (<$kind>::MAX as i128).min(i64::MAX.into()) as i64 - 95 + seed % 64
                };
                let mut raw = first;
                let past = first + 32;
                let mut total = 0i64;
                for _ in 0..$work {
                    let converted = <$kind>::try_from(raw).unwrap();
                    total += i64::try_from(converted).unwrap() & 255;
                    raw += 1;
                    if raw == past {
                        raw = first;
                    }
                }
                total
            }
            _ => panic!("invalid integer operation"),
        }
    }};
}

fn convert_i64(work: i64, seed: i64) -> i64 {
    let first = 9223372036854775552u64 + (seed % 64) as u64;
    let mut raw = first;
    let past = first + 32;
    let mut total = 0i64;
    for _ in 0..work {
        total += i64::try_from(raw).unwrap() & 255;
        raw = raw.checked_add(1).unwrap();
        if raw == past {
            raw = first;
        }
    }
    total
}

macro_rules! floating {
    ($operation:expr, $work:expr, $seed:expr, $kind:ty, $threshold:expr) => {{
        let seed = $seed;
        match $operation {
            "arithmetic" => {
                let step = (seed % 2 + 1) as $kind * 0.125;
                let mut value = (seed % 127) as $kind * 0.125;
                for _ in 0..$work {
                    value = value * 2.0 + step - 0.125;
                    if value >= 31.125 {
                        value -= 31.125;
                    }
                }
                value.to_bits() as i64
            }
            "compare" => {
                let up = (seed % 5 + 2) as $kind * 0.125;
                let down = (seed % 7 + 3) as $kind * 0.125;
                let mut value = -((seed % 13 + 1) as $kind) * 0.125;
                let mut hits = 0i64;
                for _ in 0..$work {
                    if value < 0.0 {
                        value += up;
                        hits += 1;
                    } else {
                        value -= down;
                    }
                }
                value.to_bits() as i64 ^ hits
            }
            "div" => {
                let divisor = (seed % 5 + 2) as $kind + 0.125;
                let first = (seed % 113 + 8) as $kind * 0.125;
                let past = first + 4.0;
                let mut input = first;
                let mut total = 0i64;
                for _ in 0..$work {
                    total += (input / divisor).to_bits() as i64 & 255;
                    input += 0.125;
                    if input == past {
                        input = first;
                    }
                }
                total
            }
            "convert" => {
                let first = $threshold + seed;
                let past = first + 32;
                let mut raw = first;
                let mut total = 0i64;
                for _ in 0..$work {
                    total += (raw as $kind).to_bits() as i64 & 255;
                    raw += 1;
                    if raw == past {
                        raw = first;
                    }
                }
                total
            }
            _ => panic!("invalid floating-point operation"),
        }
    }};
}

macro_rules! verify_float {
    ($seed:expr, $kind:ty, $bits:ty, $nan:expr, $infinity:expr, $negative_zero:expr) => {{
        let nan = <$kind>::from_bits($nan + $seed as $bits);
        let infinity = <$kind>::from_bits($infinity);
        let negative_zero = <$kind>::from_bits($negative_zero);
        let small = <$kind>::from_bits(($seed + 1) as $bits);
        assert!(nan.is_nan() && nan.partial_cmp(&infinity).is_none());
        assert!(infinity.partial_cmp(&nan).is_none() && negative_zero == 0.0);
        assert!(
            1.0 / negative_zero == -infinity
                && (small + small).to_bits() == 2 * ($seed + 1) as $bits
        );
    }};
}

fn run(kind: &str, operation: &str, work: i64, seed: i64) -> i64 {
    match kind {
        "i8" => integer!(operation, work, seed, i8, check),
        "i16" => integer!(operation, work, seed, i16, check),
        "i32" => integer!(operation, work, seed, i32, check),
        "i64" if operation == "convert" => convert_i64(work, seed),
        "i64" => integer!(operation, work, seed, i64, wrap),
        "u8" => integer!(operation, work, seed, u8, check),
        "u16" => integer!(operation, work, seed, u16, check),
        "u32" => integer!(operation, work, seed, u32, check),
        "u64" => integer!(operation, work, seed, u64, check),
        "f32" => floating!(operation, work, seed, f32, 16777217),
        "f64" => floating!(operation, work, seed, f64, 9007199254740993),
        _ => panic!("invalid numeric type"),
    }
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let (kind, operation) = args[1].split_once('-').unwrap();
    let work: i64 = args[2].parse().unwrap();
    assert_eq!(args[3], "1");
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work) && (0..=65535).contains(&seed));

    verify_float!(seed, f32, u32, 0x7fc00000, 0x7f800000, 0x80000000);
    verify_float!(
        seed,
        f64,
        u64,
        0x7ff8000000000000,
        0x7ff0000000000000,
        0x8000000000000000
    );
    let warmup = run(kind, operation, work / 20 + 1, seed);
    let start = Instant::now();
    let result = run(kind, operation, work, seed);
    let elapsed = start.elapsed().as_nanos();

    println!("elapsed_ns={elapsed}");
    println!("input_digest={seed}");
    println!("digest={result}");
    println!("warmup_digest={warmup}");
}
