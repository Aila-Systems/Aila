mod aot;
mod native;
mod script;
#[cfg(test)]
mod tests;

use std::collections::HashMap;
use std::fs;
use std::io::{self, Read, Write};

const MAGIC: &[u8; 8] = b"AILCORE\x01";
const REGISTERS: usize = 64;
const MAX_CODE: usize = 16_384;
const RECORD_SIZE: usize = 16;
const MEMORY_WORDS: usize = 1_048_576;
const CALL_DEPTH: usize = 65_536;

pub const USAGE: &str = "  ailang core compile <source.ail> <program.alc>\n  ailang core run <source.ail> [input-file|-]\n  ailang core exec <program.alc> [input-file|-]";

pub fn execute(args: &[String]) -> Result<(), String> {
    match args {
        [action, source, output] if action == "compile" => {
            let program = load_source(source)?;
            fs::write(output, program.encode()).map_err(|error| format!("{output}: {error}"))
        }
        [action, path, input @ ..]
            if matches!(action.as_str(), "run" | "exec") && input.len() <= 1 =>
        {
            let program = if action == "run" {
                load_source(path)?
            } else {
                Program::decode(&read_file(path)?).map_err(|error| format!("{path}: {error}"))?
            };
            run_program(&program, path, input.first().map(String::as_str))
        }
        _ => Err(format!("Usage:\n{USAGE}")),
    }
}

pub fn run_script(path: &str, input: Option<&str>) -> Result<(), String> {
    run_program(&load_script(path)?, path, input)
}

pub fn compile_script(path: &str, output: &str) -> Result<(), String> {
    let program = load_script(path)?;
    fs::write(output, program.encode()).map_err(|error| format!("{output}: {error}"))
}

pub(crate) fn executable(input: &[u8], format: crate::InputFormat) -> Result<Vec<u8>, String> {
    let program = match format {
        crate::InputFormat::Script => {
            script::compile(std::str::from_utf8(input).map_err(|_| "invalid UTF-8 source")?)
        }
        crate::InputFormat::Core => {
            Program::parse(std::str::from_utf8(input).map_err(|_| "invalid UTF-8 source")?)
        }
        crate::InputFormat::Bytecode => Program::decode(input),
    }?;
    aot::compile(&program)
}

fn load_script(path: &str) -> Result<Program, String> {
    let text = fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
    script::compile(&text).map_err(|error| format!("{path}:{error}"))
}

fn run_program(program: &Program, path: &str, input: Option<&str>) -> Result<(), String> {
    let input = match input {
        Some("-") => {
            let mut bytes = Vec::new();
            io::stdin()
                .lock()
                .read_to_end(&mut bytes)
                .map_err(|error| format!("stdin: {error}"))?;
            bytes
        }
        Some(path) => read_file(path)?,
        None => Vec::new(),
    };
    let output = native::run(program, &input).map_err(|error| format!("{path}: {error}"))?;
    io::stdout()
        .lock()
        .write_all(&output)
        .map_err(|error| format!("stdout: {error}"))
}

fn load_source(path: &str) -> Result<Program, String> {
    let input = fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
    Program::parse(&input).map_err(|error| format!("{path}:{error}"))
}

fn read_file(path: &str) -> Result<Vec<u8>, String> {
    fs::read(path).map_err(|error| format!("{path}: {error}"))
}

#[derive(Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
enum Op {
    Halt,
    Fail,
    Lit,
    Mov,
    Add,
    Sub,
    Mul,
    Div,
    Rem,
    Eq,
    Lt,
    Jmp,
    Jz,
    Call,
    Ret,
    Read,
    Write,
    Load,
    Store,
    Apply,
    Diagnostic,
    Argument,
    InputFile,
    OutputFile,
    Io,
}

#[derive(Clone, Copy)]
enum Operand {
    Register,
    Literal,
    Target,
}

impl Op {
    const TABLE: [(Self, &str, &'static [Operand]); 25] = {
        use Operand::{Literal as N, Register as R, Target as T};
        [
            (Self::Halt, "halt", &[]),
            (Self::Fail, "fail", &[]),
            (Self::Lit, "lit", &[R, N]),
            (Self::Mov, "mov", &[R, R]),
            (Self::Add, "add", &[R, R, R]),
            (Self::Sub, "sub", &[R, R, R]),
            (Self::Mul, "mul", &[R, R, R]),
            (Self::Div, "div", &[R, R, R]),
            (Self::Rem, "rem", &[R, R, R]),
            (Self::Eq, "eq", &[R, R, R]),
            (Self::Lt, "lt", &[R, R, R]),
            (Self::Jmp, "jmp", &[T]),
            (Self::Jz, "jz", &[R, T]),
            (Self::Call, "call", &[T]),
            (Self::Ret, "ret", &[]),
            (Self::Read, "read", &[R]),
            (Self::Write, "write", &[R]),
            (Self::Load, "load", &[R, R]),
            (Self::Store, "store", &[R, R]),
            (Self::Apply, "apply", &[T]),
            (Self::Diagnostic, "diag", &[R]),
            (Self::Argument, "argv", &[R, R, R]),
            (Self::InputFile, "input", &[R]),
            (Self::OutputFile, "out", &[R]),
            (Self::Io, "io", &[R, R, R]),
        ]
    };
}

struct Instruction {
    op: Op,
    args: [u32; 3],
}

struct Program(Vec<Instruction>);

impl Program {
    fn parse(input: &str) -> Result<Self, String> {
        let mut tokens = input.lines().enumerate().flat_map(|(line, text)| {
            text.split_once('#')
                .map_or(text, |(code, _)| code)
                .split(|ch: char| matches!(ch, ' ' | '\t'..='\r'))
                .filter(|token| !token.is_empty())
                .map(move |token| (line + 1, token))
        });
        let mut labels = HashMap::new();
        let mut unresolved = Vec::new();
        let mut code = Vec::new();
        while let Some((line, token)) = tokens.next() {
            if token == "rule" {
                let (line, label) = tokens
                    .next()
                    .ok_or_else(|| format!("{line}: missing rule name"))?;
                if !valid_label(label) {
                    return Err(format!("{line}: invalid rule name `{label}`"));
                }
                if labels.len() == MAX_CODE {
                    return Err(format!("{line}: too many rules (limit {MAX_CODE})"));
                }
                if labels.insert(label, code.len()).is_some() {
                    return Err(format!("{line}: duplicate rule `{label}`"));
                }
                continue;
            }
            let &(op, _, operands) = Op::TABLE
                .iter()
                .find(|(_, name, _)| *name == token)
                .ok_or_else(|| format!("{line}: unknown instruction `{token}`"))?;
            if code.len() == MAX_CODE {
                return Err(format!("{line}: too many instructions (limit {MAX_CODE})"));
            }
            let mut args = [0; 3];
            for (index, kind) in operands.iter().enumerate() {
                let (line, value) = tokens
                    .next()
                    .ok_or_else(|| format!("{line}: missing operand for `{token}`"))?;
                match kind {
                    Operand::Target if valid_label(value) => {
                        unresolved.push((line, code.len(), index, value))
                    }
                    Operand::Target => return Err(format!("{line}: invalid target `{value}`")),
                    Operand::Register | Operand::Literal => {
                        let number = decimal(value)
                            .ok_or_else(|| format!("{line}: invalid integer `{value}`"))?;
                        if matches!(kind, Operand::Register) && number as usize >= REGISTERS {
                            return Err(format!(
                                "{line}: register `{number}` is outside 0..{REGISTERS}"
                            ));
                        }
                        args[index] = number;
                    }
                }
            }
            code.push(Instruction { op, args });
        }
        if code.is_empty() {
            return Err("1: program has no instructions".into());
        }
        for (line, index, arg, name) in unresolved {
            let target = labels
                .get(name)
                .ok_or_else(|| format!("{line}: unknown rule `{name}`"))?;
            if *target >= code.len() {
                return Err(format!(
                    "{line}: rule `{name}` has no instruction to execute"
                ));
            }
            code[index].args[arg] = *target as u32;
        }
        Ok(Self(code))
    }

    fn encode(&self) -> Vec<u8> {
        let mut bytes = Vec::with_capacity(MAGIC.len() + self.0.len() * RECORD_SIZE);
        bytes.extend_from_slice(MAGIC);
        for instruction in &self.0 {
            for value in [
                instruction.op as u32,
                instruction.args[0],
                instruction.args[1],
                instruction.args[2],
            ] {
                bytes.extend_from_slice(&value.to_le_bytes());
            }
        }
        bytes
    }

    fn decode(bytes: &[u8]) -> Result<Self, String> {
        let body = bytes
            .strip_prefix(MAGIC)
            .ok_or("invalid AILang Core header")?;
        let count = body.len() / RECORD_SIZE;
        if !body.len().is_multiple_of(RECORD_SIZE) || !(1..=MAX_CODE).contains(&count) {
            return Err("invalid AILang Core bytecode length".into());
        }
        let mut code = Vec::with_capacity(count);
        for (index, bytes) in body.chunks_exact(RECORD_SIZE).enumerate() {
            let word = |position: usize| {
                u32::from_le_bytes(bytes[position..position + 4].try_into().unwrap())
            };
            let &(op, _, operands) = Op::TABLE
                .get(word(0) as usize)
                .ok_or_else(|| format!("instruction {}: unknown opcode", index + 1))?;
            let args = [word(4), word(8), word(12)];
            for (position, &value) in args.iter().enumerate() {
                let valid = match operands.get(position) {
                    Some(Operand::Register) => (value as usize) < REGISTERS,
                    Some(Operand::Target) => (value as usize) < count,
                    Some(Operand::Literal) => true,
                    None => value == 0,
                };
                if !valid {
                    return Err(format!(
                        "instruction {}: invalid operand {}",
                        index + 1,
                        position + 1
                    ));
                }
            }
            code.push(Instruction { op, args });
        }
        Ok(Self(code))
    }
}

fn valid_label(label: &str) -> bool {
    let mut bytes = label.bytes();
    label.len() <= 8
        && bytes.next().is_some_and(|b| b.is_ascii_lowercase())
        && bytes.all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

fn decimal(token: &str) -> Option<u32> {
    if token.bytes().all(|byte| byte.is_ascii_digit()) {
        token.parse().ok()
    } else {
        None
    }
}
