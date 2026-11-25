#![cfg(all(target_os = "linux", target_arch = "x86_64"))]

use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

struct Workspace(PathBuf);

impl Workspace {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        loop {
            let name = format!(
                "ailang-aot-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            );
            let path = std::env::temp_dir().join(name);
            match fs::create_dir(&path) {
                Ok(()) => return Self(path),
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(error) => panic!("cannot create test directory: {error}"),
            }
        }
    }

    fn write(&self, name: &str, data: impl AsRef<[u8]>) -> PathBuf {
        let path = self.0.join(name);
        fs::write(&path, data).unwrap();
        path
    }

    fn compile(&self, source: &Path, flag: Option<&str>, output: &str) -> PathBuf {
        let image = self.0.join(output);
        let result = Command::new(env!("CARGO_BIN_EXE_ailangc"))
            .args(flag)
            .arg(source)
            .arg("-o")
            .arg(&image)
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        );
        image
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn run(image: &Path, input: &Path) -> Output {
    Command::new(image)
        .stdin(File::open(input).unwrap())
        .output()
        .unwrap()
}

fn run_jit(source: &Path, input: &Path, core: bool) -> Output {
    let mut jit = Command::new(env!("CARGO_BIN_EXE_ailang"));
    if core {
        jit.arg("core");
    }
    jit.arg("run").arg(source);
    if !core {
        jit.arg("--input");
    }
    jit.arg(input).output().unwrap()
}

fn assert_success(output: Output, expected: &[u8]) {
    assert!(
        output.status.success(),
        "{}: {}",
        output.status,
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stderr.is_empty());
    assert_eq!(output.stdout, expected);
}

#[test]
fn native_scripts_match_jit_for_arithmetic_recursion_memory_and_io() {
    let work = Workspace::new();
    let source = work.write(
        "sample.ail",
        r#"
        function fib(n) {
            if (n <= 1) { return n; }
            return fib(n - 1) + fib(n - 2);
        }
        const max = 4294967295 * 2147483648 + 2147483647;
        if (max + 1 < 0 && -7 / 3 === -2 && -7 % 3 === -1) {
            memory[1048575] = fib(8) + 44;
            write(memory[1048575]);
        }
        write(memory[0]);
        while (true) {
            const byte = read();
            if (byte < 0) { break; }
            write(byte);
        }
    "#,
    );
    let payload: Vec<_> = (0..=255_u8).cycle().take(65_536).collect();
    let input = work.write("input", &payload);
    let mut expected = b"A\0".to_vec();
    expected.extend_from_slice(&payload);

    let image = work.compile(&source, None, "sample");
    assert_success(run_jit(&source, &input, false), &expected);
    assert_success(run(&image, &input), &expected);
    let contents = fs::read(&image).unwrap();
    assert_eq!(&contents[..6], b"\x7fELF\x02\x01");
    assert_eq!(
        contents,
        fs::read(work.compile(&source, None, "again")).unwrap()
    );
}

#[test]
fn native_core_matches_jit_calls_and_runtime_failures() {
    let work = Workspace::new();
    let input = work.write("input", []);
    let calls = work.write(
        "calls.ail",
        r#"
        lit 1 65
        call update
        write 1
        apply framed
        write 1
        write 0
        halt
        rule update
        lit 1 66
        ret
        rule framed
        lit 1 68
        lit 0 67
        ret
    "#,
    );
    let image = work.compile(&calls, Some("--core"), "calls");
    assert_success(run_jit(&calls, &input, true), b"BBC");
    assert_success(run(&image, &input), b"BBC");

    for (source, diagnostic) in [
        (
            "lit 0 65\nwrite 0\nfail",
            "program rejected its input (fail)",
        ),
        (
            "lit 1 0\nsub 1 1 1\nlit 0 1\nsub 1 1 0\nload 0 1\nhalt",
            "memory address out of range",
        ),
        (
            "lit 1 1048576\nstore 1 0\nhalt",
            "memory address out of range",
        ),
        ("div 0 0 0\nhalt", "division by zero or overflow"),
        ("rem 0 0 0\nhalt", "remainder by zero or overflow"),
        (
            "lit 0 2147483648\nmul 0 0 0\nlit 1 2\nmul 0 0 1\nlit 1 1\nsub 1 2 1\ndiv 0 0 1\nhalt",
            "division by zero or overflow",
        ),
        ("lit 0 256\nwrite 0\nhalt", "write expects a byte in 0..256"),
        ("ret", "return with an empty call stack"),
        ("rule recurse\napply recurse\nhalt", "call stack overflow"),
        ("lit 0 65", "execution reached the end without halt"),
    ] {
        let path = work.write("failure.ail", source);
        let image = work.compile(&path, Some("--core"), "failure");
        for result in [run_jit(&path, &input, true), run(&image, &input)] {
            assert_eq!(result.status.code(), Some(2), "{source}");
            assert!(result.stdout.is_empty(), "{source}");
            assert!(
                String::from_utf8_lossy(&result.stderr)
                    .trim_end()
                    .ends_with(diagnostic),
                "{source}: {:?}",
                result.stderr
            );
        }
    }
}

#[test]
fn stage0_builds_a_native_core_compiler_from_source_and_bytecode() {
    let work = Workspace::new();
    let source = work.write("compiler.ail", include_str!("../bootstrap/compiler.ail"));
    let bytecode = work.0.join("compiler.alc");
    let seed = Command::new(env!("CARGO_BIN_EXE_ailang"))
        .args(["core", "compile"])
        .arg(&source)
        .arg(&bytecode)
        .output()
        .unwrap();
    assert_success(seed, b"");
    let image = work.compile(&source, Some("--core"), "compiler");
    let from_bytecode = work.compile(&bytecode, Some("--bytecode"), "compiler-from-bytecode");
    assert_eq!(fs::read(&image).unwrap(), fs::read(&from_bytecode).unwrap());
    assert_success(run(&image, &source), &fs::read(&bytecode).unwrap());
}

#[test]
fn ailang_backend_matches_rust_and_checks_input_records() {
    let work = Workspace::new();
    let backend_source = work.write("aot.ail", include_str!("../bootstrap/aot.ail"));
    let backend = work.compile(&backend_source, None, "backend");
    for (name, source, core) in [
        ("hello", include_str!("../examples/script/hello.ail"), false),
        ("echo", include_str!("../examples/script/echo.ail"), false),
        ("compiler", include_str!("../bootstrap/compiler.ail"), true),
    ] {
        let source = work.write("program.ail", source);
        let bytecode = work.0.join("program.alc");
        let mut producer = Command::new(env!("CARGO_BIN_EXE_ailang"));
        if core {
            producer.arg("core");
        }
        assert_success(
            producer
                .arg("compile")
                .arg(&source)
                .arg(&bytecode)
                .output()
                .unwrap(),
            b"",
        );
        let expected = work.compile(&bytecode, Some("--bytecode"), name);
        assert_success(run(&backend, &bytecode), &fs::read(expected).unwrap());
    }

    let mut record = b"AILCORE\x01".to_vec();
    for field in [11_u32, 1, 0, 0] {
        record.extend_from_slice(&field.to_le_bytes());
    }
    for bytes in [
        b"AILCORE\x01".as_slice(),
        b"AILCORE\x01\x02",
        record.as_slice(),
    ] {
        let corrupt = work.write("bad.alc", bytes);
        let result = run(&backend, &corrupt);
        assert_eq!(result.status.code(), Some(2));
        assert!(result.stdout.is_empty());
    }
}

#[test]
fn ailang_lexer_preserves_tokens_and_source_locations() {
    let work = Workspace::new();
    let driver = r#"
        function tokenWord(value) {
            let bytes = 4;
            if (value < 0) { value = value + 4294967295 + 1; }
            while (bytes > 0) {
                write(value % 256);
                value = value / 256;
                bytes = bytes - 1;
            }
        }
        lexStart();
        while (true) {
            const kind = lexNext();
            tokenWord(kind);
            tokenWord(lexLine());
            tokenWord(lexColumn());
            if (kind === 2) { tokenWord(lexValue()); }
            if (kind === 1 || kind === 3) {
                tokenWord(lexLength());
                let index = 0;
                while (index < lexLength()) {
                    write(memory[lexValue() + index]);
                    index = index + 1;
                }
            }
            if (kind <= 0) { break; }
        }
    "#;
    let program = work.write(
        "lex.ail",
        [include_str!("../bootstrap/lexer.ail"), driver].concat(),
    );
    let lexer = work.compile(&program, None, "lexer");
    let input = work.write(
        "source.ail",
        "\u{2003}/* ё */\nlet item = 0xAf; // a comment\nwrite(\"ё\\n\");\n",
    );
    let mut expected = Vec::new();
    for (kind, line, column, extra) in [
        (1_i32, 2_i32, 1_i32, b"\x03\0\0\0let".as_slice()),
        (1, 2, 5, b"\x04\0\0\0item"),
        (61, 2, 10, b""),
        (2, 2, 12, b"\xaf\0\0\0"),
        (59, 2, 16, b""),
        (1, 3, 1, b"\x05\0\0\0write"),
        (40, 3, 6, b""),
        (3, 3, 7, b"\x03\0\0\0\xd1\x91\n"),
        (41, 3, 12, b""),
        (59, 3, 13, b""),
        (0, 4, 1, b""),
    ] {
        for field in [kind, line, column] {
            expected.extend_from_slice(&field.to_le_bytes());
        }
        expected.extend_from_slice(extra);
    }
    assert_success(run(&lexer, &input), &expected);

    let invalid = work.write("invalid.ail", b"  0x");
    assert_success(
        run(&lexer, &invalid),
        b"\xff\xff\xff\xff\x01\0\0\0\x03\0\0\0",
    );
}
