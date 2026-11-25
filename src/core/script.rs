mod lexer;
mod parser;

use std::collections::HashMap;

use self::lexer::{Span, Symbol};
use self::parser::{Expression, ExpressionKind, Statement, StatementKind};
use super::{Instruction, MAX_CODE, Op, Program, REGISTERS};

const RETURN: u32 = 0;
const FIRST_ARGUMENT: u32 = 1;
const MAX_ARGUMENTS: usize = 8;
const FIRST_LOCAL: u32 = FIRST_ARGUMENT + MAX_ARGUMENTS as u32;

pub(super) fn compile(input: &str) -> Result<Program, String> {
    let script = parser::parse(input)?;
    let mut compiler = Compiler::new();
    for function in &script.functions {
        let arity = function.parameters.len();
        if arity > MAX_ARGUMENTS {
            return Err(function
                .span
                .error(format!("at most {MAX_ARGUMENTS} parameters are supported")));
        }
        let info = Function { arity, address: 0 };
        if compiler
            .functions
            .insert(function.name.clone(), info)
            .is_some()
        {
            return Err(function
                .span
                .error(format!("duplicate function `{}`", function.name)));
        }
    }

    compiler.statements(&script.body)?;
    compiler.emit(Op::Halt, [0; 3]);

    compiler.in_function = true;
    for function in &script.functions {
        compiler.functions.get_mut(&function.name).unwrap().address = compiler.code.len();
        compiler.scopes[0].clear();
        compiler.next_register = FIRST_LOCAL;
        for (index, (name, span)) in function.parameters.iter().enumerate() {
            let register = compiler.register(*span)?;
            compiler.bind(name, register, true, *span)?;
            compiler.emit(Op::Mov, [register, FIRST_ARGUMENT + index as u32, 0]);
        }
        compiler.statements(&function.body)?;
        compiler.emit(Op::Lit, [RETURN, 0, 0]);
        compiler.emit(Op::Ret, [0; 3]);
    }

    if compiler.code.len() > MAX_CODE {
        return Err(script
            .end
            .error(format!("script exceeds {MAX_CODE} bytecode instructions")));
    }
    for (index, name) in compiler.calls {
        compiler.code[index].args[0] = compiler.functions[&name].address as u32;
    }
    Ok(Program(compiler.code))
}

#[derive(Clone, Copy)]
struct Binding {
    register: u32,
    mutable: bool,
}

struct Function {
    arity: usize,
    address: usize,
}

struct Loop {
    start: usize,
    breaks: Vec<usize>,
}

struct Compiler {
    code: Vec<Instruction>,
    scopes: Vec<HashMap<String, Binding>>,
    next_register: u32,
    loops: Vec<Loop>,
    functions: HashMap<String, Function>,
    calls: Vec<(usize, String)>,
    in_function: bool,
}

impl Compiler {
    fn new() -> Self {
        Self {
            code: Vec::new(),
            scopes: vec![HashMap::new()],
            next_register: FIRST_LOCAL,
            loops: Vec::new(),
            functions: HashMap::new(),
            calls: Vec::new(),
            in_function: false,
        }
    }

    fn statements(&mut self, statements: &[Statement]) -> Result<(), String> {
        for statement in statements {
            self.statement(statement)?;
        }
        Ok(())
    }

    fn block(&mut self, statements: &[Statement]) -> Result<(), String> {
        let mark = self.next_register;
        self.scopes.push(HashMap::new());
        self.statements(statements)?;
        self.scopes.pop();
        self.next_register = mark;
        Ok(())
    }

    fn statement(&mut self, statement: &Statement) -> Result<(), String> {
        use StatementKind::*;
        let span = statement.span;
        let mark = self.next_register;
        match &statement.kind {
            Declare {
                name,
                mutable,
                value,
            } => {
                let register = self.value(value)?;
                self.bind(name, register, *mutable, span)?;
                return Ok(());
            }
            Assign { target, value } => match &target.kind {
                ExpressionKind::Variable(name) => {
                    let binding = self.binding(name, target.span)?;
                    if !binding.mutable {
                        return Err(target
                            .span
                            .error(format!("cannot assign to const `{name}`")));
                    }
                    let operand = self.value(value)?;
                    self.emit(Op::Mov, [binding.register, operand, 0]);
                }
                ExpressionKind::Memory(index) => {
                    let address = self.value(index)?;
                    let operand = self.value(value)?;
                    self.emit(Op::Store, [address, operand, 0]);
                }
                _ => {
                    return Err(target
                        .span
                        .error("expected a variable or memory cell on the left of `=`"));
                }
            },
            Expression(expression) => {
                self.value(expression)?;
            }
            Block(statements) => self.block(statements)?,
            If {
                condition,
                on_true,
                otherwise,
            } => {
                let condition = self.value(condition)?;
                let skip = self.emit(Op::Jz, [condition, 0, 0]);
                self.next_register = mark;
                self.block(on_true)?;
                if let Some(otherwise) = otherwise {
                    let end = self.emit(Op::Jmp, [0; 3]);
                    self.patch_here(skip, 1);
                    self.statement(otherwise)?;
                    self.patch_here(end, 0);
                } else {
                    self.patch_here(skip, 1);
                }
            }
            While { condition, body } => {
                let start = self.code.len();
                let condition = self.value(condition)?;
                let exit = self.emit(Op::Jz, [condition, 0, 0]);
                self.next_register = mark;
                self.loops.push(Loop {
                    start,
                    breaks: Vec::new(),
                });
                self.block(body)?;
                self.emit(Op::Jmp, [start as u32, 0, 0]);
                self.patch_here(exit, 1);
                for jump in self.loops.pop().unwrap().breaks {
                    self.patch_here(jump, 0);
                }
            }
            Break => {
                if self.loops.is_empty() {
                    return Err(span.error("`break` outside a loop"));
                }
                let jump = self.emit(Op::Jmp, [0; 3]);
                self.loops.last_mut().unwrap().breaks.push(jump);
            }
            Continue => {
                let start = self
                    .loops
                    .last()
                    .ok_or_else(|| span.error("`continue` outside a loop"))?
                    .start;
                self.emit(Op::Jmp, [start as u32, 0, 0]);
            }
            Return(value) => {
                if !self.in_function {
                    return Err(span.error("`return` outside a function"));
                }
                if let Some(value) = value {
                    let register = self.value(value)?;
                    self.emit(Op::Mov, [RETURN, register, 0]);
                } else {
                    self.emit(Op::Lit, [RETURN, 0, 0]);
                }
                self.emit(Op::Ret, [0; 3]);
            }
        }
        self.next_register = mark;
        Ok(())
    }

    fn value(&mut self, expression: &Expression) -> Result<u32, String> {
        let register = self.register(expression.span)?;
        self.expression(expression, register)?;
        Ok(register)
    }

    fn expression(&mut self, expression: &Expression, target: u32) -> Result<(), String> {
        use ExpressionKind::*;
        let mark = self.next_register;
        let span = expression.span;
        match &expression.kind {
            Integer(value) => {
                self.emit(Op::Lit, [target, *value, 0]);
            }
            Text(_) => {
                return Err(
                    span.error("a string literal requires `write`, `writeError` or `copyBytes`")
                );
            }
            Variable(name) => {
                let register = self.binding(name, span)?.register;
                self.emit(Op::Mov, [target, register, 0]);
            }
            Memory(index) => {
                self.expression(index, target)?;
                self.emit(Op::Load, [target, target, 0]);
            }
            Call(name, args) => self.call(name, args, target, span)?,
            Unary(symbol, operand) => {
                self.expression(operand, target)?;
                let zero = self.register(span)?;
                self.emit(Op::Lit, [zero, 0, 0]);
                let op = if *symbol == Symbol::Minus {
                    Op::Sub
                } else {
                    Op::Eq
                };
                self.emit(op, [target, zero, target]);
            }
            Binary(symbol, left, right) => {
                self.expression(left, target)?;
                self.binary(*symbol, right, target, span)?;
            }
        }
        self.next_register = mark;
        Ok(())
    }

    fn binary(
        &mut self,
        symbol: Symbol,
        right: &Expression,
        target: u32,
        span: Span,
    ) -> Result<(), String> {
        use Symbol::*;
        if matches!(symbol, And | Or) {
            let zero_branch = self.emit(Op::Jz, [target, 0, 0]);
            let jump = if symbol == Or {
                self.emit(Op::Lit, [target, 1, 0]);
                let jump = self.emit(Op::Jmp, [0; 3]);
                self.patch_here(zero_branch, 1);
                (jump, 0)
            } else {
                (zero_branch, 1)
            };
            self.expression(right, target)?;
            self.boolean_not(target, span)?;
            self.boolean_not(target, span)?;
            self.patch_here(jump.0, jump.1);
            return Ok(());
        }

        let other = self.value(right)?;
        let (op, left, right) = match symbol {
            Plus => (Op::Add, target, other),
            Minus => (Op::Sub, target, other),
            Star => (Op::Mul, target, other),
            Slash => (Op::Div, target, other),
            Percent => (Op::Rem, target, other),
            Equal | NotEqual => (Op::Eq, target, other),
            Less | GreaterEqual => (Op::Lt, target, other),
            Greater | LessEqual => (Op::Lt, other, target),
            _ => unreachable!("parser produces only binary operators"),
        };
        self.emit(op, [target, left, right]);
        if matches!(symbol, NotEqual | LessEqual | GreaterEqual) {
            self.boolean_not(target, span)?;
        }
        Ok(())
    }

    fn call(
        &mut self,
        name: &str,
        args: &[Expression],
        target: u32,
        span: Span,
    ) -> Result<(), String> {
        match name {
            "fail" => {
                check_arity(name, 0, args.len(), span)?;
                self.emit(Op::Fail, [0; 3]);
            }
            "read" => {
                check_arity(name, 0, args.len(), span)?;
                self.emit(Op::Read, [target, 0, 0]);
            }
            "argument" | "linuxIo" => {
                check_arity(name, 2, args.len(), span)?;
                self.expression(&args[0], target)?;
                let address = self.value(&args[1])?;
                let op = if name == "argument" {
                    Op::Argument
                } else {
                    Op::Io
                };
                self.emit(op, [target, target, address]);
            }
            "inputFrom" | "outputTo" => {
                check_arity(name, 1, args.len(), span)?;
                self.expression(&args[0], target)?;
                let op = if name == "inputFrom" {
                    Op::InputFile
                } else {
                    Op::OutputFile
                };
                self.emit(op, [target, 0, 0]);
                self.emit(Op::Lit, [target, 0, 0]);
            }
            "write" | "writeError" => {
                check_arity(name, 1, args.len(), span)?;
                let op = if name == "write" {
                    Op::Write
                } else {
                    Op::Diagnostic
                };
                if let ExpressionKind::Text(text) = &args[0].kind {
                    for byte in text.bytes() {
                        self.emit(Op::Lit, [target, u32::from(byte), 0]);
                        self.emit(op, [target, 0, 0]);
                    }
                } else {
                    self.expression(&args[0], target)?;
                    self.emit(op, [target, 0, 0]);
                }
                self.emit(Op::Lit, [target, 0, 0]);
            }
            "copyBytes" => {
                check_arity(name, 2, args.len(), span)?;
                let ExpressionKind::Text(text) = &args[1].kind else {
                    return Err(args[1].span.error("`copyBytes` expects a string literal"));
                };
                self.expression(&args[0], target)?;
                if !text.is_empty() {
                    let byte = self.register(span)?;
                    let one = self.register(span)?;
                    self.emit(Op::Lit, [one, 1, 0]);
                    for value in text.bytes() {
                        self.emit(Op::Lit, [byte, u32::from(value), 0]);
                        self.emit(Op::Store, [target, byte, 0]);
                        self.emit(Op::Add, [target, target, one]);
                    }
                }
                self.emit(Op::Lit, [target, text.len() as u32, 0]);
            }
            _ => {
                let function = self
                    .functions
                    .get(name)
                    .ok_or_else(|| span.error(format!("unknown function `{name}`")))?;
                check_arity(name, function.arity, args.len(), span)?;
                let registers = args
                    .iter()
                    .map(|arg| self.value(arg))
                    .collect::<Result<Vec<_>, _>>()?;
                for (index, register) in registers.into_iter().enumerate() {
                    self.emit(Op::Mov, [FIRST_ARGUMENT + index as u32, register, 0]);
                }
                let call = self.emit(Op::Apply, [0; 3]);
                self.calls.push((call, name.to_owned()));
                self.emit(Op::Mov, [target, RETURN, 0]);
            }
        }
        Ok(())
    }

    fn bind(&mut self, name: &str, register: u32, mutable: bool, span: Span) -> Result<(), String> {
        use std::collections::hash_map::Entry;
        match self.scopes.last_mut().unwrap().entry(name.to_owned()) {
            Entry::Occupied(_) => {
                Err(span.error(format!("duplicate variable `{name}` in this block")))
            }
            Entry::Vacant(entry) => {
                entry.insert(Binding { register, mutable });
                Ok(())
            }
        }
    }

    fn binding(&self, name: &str, span: Span) -> Result<Binding, String> {
        self.scopes
            .iter()
            .rev()
            .find_map(|scope| scope.get(name).copied())
            .ok_or_else(|| span.error(format!("unknown variable `{name}`")))
    }

    fn boolean_not(&mut self, target: u32, span: Span) -> Result<(), String> {
        let zero = self.register(span)?;
        self.emit(Op::Lit, [zero, 0, 0]);
        self.emit(Op::Eq, [target, target, zero]);
        self.next_register = zero;
        Ok(())
    }

    fn register(&mut self, span: Span) -> Result<u32, String> {
        let register = self.next_register;
        if register as usize >= REGISTERS {
            return Err(span.error("too many live variables or temporary values"));
        }
        self.next_register += 1;
        Ok(register)
    }

    fn patch_here(&mut self, instruction: usize, operand: usize) {
        self.code[instruction].args[operand] = self.code.len() as u32;
    }

    fn emit(&mut self, op: Op, args: [u32; 3]) -> usize {
        let index = self.code.len();
        self.code.push(Instruction { op, args });
        index
    }
}

fn check_arity(name: &str, expected: usize, actual: usize, span: Span) -> Result<(), String> {
    if expected == actual {
        Ok(())
    } else {
        Err(span.error(format!(
            "`{name}` expects {expected} argument(s), got {actual}"
        )))
    }
}
