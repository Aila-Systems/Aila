use super::{MAGIC, Program, native, script};

#[test]
fn compiler_rebuilds_itself_and_runs_an_independent_program() {
    let compiler = include_str!("../../bootstrap/compiler.ail");
    let stage0 = Program::parse(compiler).expect("Rust bootstrap compiler");
    let stage1 = native::run(&stage0, compiler.as_bytes()).expect("first self rebuild");
    let stage1_program = Program::decode(&stage1).expect("first self-produced image");
    let stage2 = native::run(&stage1_program, compiler.as_bytes()).expect("second self rebuild");
    assert_eq!(stage0.encode(), stage1);
    assert_eq!(stage1, stage2);

    let stage2_program = Program::decode(&stage2).expect("second self-produced image");
    let echo = include_str!("../../examples/core/echo.ail");
    let echo_image = native::run(&stage2_program, echo.as_bytes()).expect("self-built compiler");
    let echo_program = Program::decode(&echo_image).expect("compiled echo");
    let input: Vec<_> = (0..=u8::MAX).collect();
    assert_eq!(native::run(&echo_program, &input).unwrap(), input);
    assert!(native::run(&stage2_program, b"jmp absent").is_err());

    let framed_call =
        "lit 1 65\napply callee\nwrite 1\nwrite 0\nhalt\nrule callee\nlit 1 66\nlit 0 67\nret";
    let framed_image = native::run(&stage2_program, framed_call.as_bytes()).unwrap();
    assert_eq!(framed_image, Program::parse(framed_call).unwrap().encode());
    assert_eq!(
        native::run(&Program::decode(&framed_image).unwrap(), &[]).unwrap(),
        b"AC"
    );
}

#[test]
fn scripts_keep_local_values_across_recursive_calls_and_short_circuit_io() {
    let input = r#"
        function fib(n) {
            if (n <= 1) { return n; }
            return fib(n - 1) + fib(n - 2);
        }
        const base = 44;
        memory[0] = base + fib(8);
        if (false && read()) { write("unexpected"); }
        if (true || read()) { write(memory[0]); }
        write(read());
    "#;
    let image = script::compile(input).unwrap().encode();
    let program = Program::decode(&image).unwrap();
    assert_eq!(native::run(&program, b"Z!").unwrap(), b"AZ");

    let error = script::compile("const count = 1;\ncount = 2;")
        .err()
        .unwrap();
    assert_eq!(error, "2:1: cannot assign to const `count`");
}

#[test]
fn invalid_bytecode_operands_and_dynamic_memory_addresses_are_rejected() {
    let mut image = Program::parse("lit 0 10\nhalt").unwrap().encode();
    let first_operand = MAGIC.len() + 4;
    image[first_operand..first_operand + 4].copy_from_slice(&64_u32.to_le_bytes());
    assert_eq!(
        Program::decode(&image).err().as_deref(),
        Some("instruction 1: invalid operand 1")
    );

    let program = Program::parse("lit 0 1048576\nload 1 0\nhalt").unwrap();
    assert_eq!(
        native::run(&program, &[]).err().as_deref(),
        Some("memory address out of range")
    );
}
