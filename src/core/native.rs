use std::io::{self, Write as _};

use cranelift_codegen::ir::condcodes::IntCC;
use cranelift_codegen::ir::{
    AbiParam, Block, FuncRef, InstBuilder, MemFlagsData, UserFuncName, Value, types,
};
use cranelift_frontend::{FunctionBuilder, FunctionBuilderContext, Switch};
use cranelift_jit::{JITBuilder, JITModule};
use cranelift_module::{Linkage, Module, default_libcall_names};

use crate::jit::CodeMemory;

use super::{CALL_DEPTH, Instruction, MEMORY_WORDS, Op, Program, REGISTERS};

pub(super) fn run(program: &Program, input: &[u8]) -> Result<Vec<u8>, String> {
    let mut builder =
        JITBuilder::new(default_libcall_names()).map_err(|error| error.to_string())?;
    builder.symbol("ailang_core_host", host_service as *const u8);
    let mut memory = CodeMemory::new(JITModule::new(builder));
    let module = memory.module_mut();
    let pointer = module.target_config().pointer_type();

    let mut signature = module.make_signature();
    signature.params.extend([AbiParam::new(pointer); 2]);
    signature.returns.push(AbiParam::new(types::I64));
    let entry = module
        .declare_function("ailang_core_entry", Linkage::Local, &signature)
        .map_err(|error| error.to_string())?;
    let mut context = module.make_context();
    context.func.name = UserFuncName::user(0, entry.as_u32());
    context.func.signature = signature;

    let mut host_signature = module.make_signature();
    host_signature.params.extend([AbiParam::new(pointer); 2]);
    host_signature.params.extend([AbiParam::new(types::I64); 3]);
    host_signature.returns.push(AbiParam::new(types::I64));
    let host = module
        .declare_function("ailang_core_host", Linkage::Import, &host_signature)
        .map_err(|error| error.to_string())?;
    let host_call = module.declare_func_in_func(host, &mut context.func);

    let mut builder_context = FunctionBuilderContext::new();
    let mut builder = FunctionBuilder::new(&mut context.func, &mut builder_context);
    let start = builder.create_block();
    builder.append_block_params_for_function_params(start);
    builder.switch_to_block(start);
    let registers = builder.block_params(start)[0];
    let host = builder.block_params(start)[1];

    let blocks: Vec<_> = program.0.iter().map(|_| builder.create_block()).collect();
    let fell_off = builder.create_block();
    let failed = builder.create_block();
    let return_to = builder.create_block();
    builder.append_block_param(return_to, types::I64);
    builder.ins().jump(blocks[0], &[]);

    let mut lowering = Lowering {
        builder,
        registers,
        host,
        host_call,
        blocks,
        fell_off,
        failed,
        return_to,
    };
    let mut returns = Switch::new();
    for (pc, instruction) in program.0.iter().enumerate() {
        if matches!(instruction.op, Op::Call | Op::Apply)
            && let Some(&continuation) = lowering.blocks.get(pc + 1)
        {
            returns.set_entry((pc + 1) as u128, continuation);
        }
        lowering.instruction(pc, instruction);
    }

    let return_to = lowering.return_to;
    lowering.builder.switch_to_block(return_to);
    let destination = lowering.builder.block_params(return_to)[0];
    returns.emit(&mut lowering.builder, destination, fell_off);

    lowering.builder.switch_to_block(fell_off);
    let zero = lowering.constant(0);
    lowering.call_host(Service::FellOff, zero, zero);
    lowering.builder.ins().jump(failed, &[]);

    lowering.builder.switch_to_block(failed);
    let error = lowering.constant(1);
    lowering.builder.ins().return_(&[error]);
    lowering.builder.seal_all_blocks();
    lowering.builder.finalize(module.target_config());
    module
        .define_function(entry, &mut context)
        .map_err(|error| error.to_string())?;
    module
        .finalize_definitions()
        .map_err(|error| error.to_string())?;

    type NativeEntry = for<'a> extern "C" fn(*mut [i64; REGISTERS], *mut Host<'a>) -> i64;
    // SAFETY: The finalized code has this native signature and is called
    // synchronously while `memory`, both arguments and the input are alive.
    let invoke = unsafe {
        std::mem::transmute::<*const u8, NativeEntry>(module.get_finalized_function(entry))
    };
    let mut registers = [0; REGISTERS];
    let mut host = Host::new(input);
    if invoke(&mut registers, &mut host) == 0 {
        Ok(host.output)
    } else {
        Err(host.error.unwrap_or("unknown runtime error").into())
    }
}

struct Lowering<'a> {
    builder: FunctionBuilder<'a>,
    registers: Value,
    host: Value,
    host_call: FuncRef,
    blocks: Vec<Block>,
    fell_off: Block,
    failed: Block,
    return_to: Block,
}

impl Lowering<'_> {
    fn instruction(&mut self, pc: usize, instruction: &Instruction) {
        use Op::*;

        let [a, b, c] = instruction.args;
        let op = instruction.op;
        let next = self.blocks.get(pc + 1).copied().unwrap_or(self.fell_off);
        self.builder.switch_to_block(self.blocks[pc]);

        match op {
            Halt => {
                let status = self.constant(0);
                self.builder.ins().return_(&[status]);
            }
            Fail => {
                let zero = self.constant(0);
                self.call_host(Service::Fail, zero, zero);
                self.builder.ins().jump(self.failed, &[]);
            }
            Jmp => {
                self.builder.ins().jump(self.blocks[a as usize], &[]);
            }
            Jz => {
                let value = self.read_register(a);
                self.builder
                    .ins()
                    .brif(value, next, &[], self.blocks[b as usize], &[]);
            }
            Call | Apply => {
                let return_address = self.constant((pc + 1) as i64);
                let save_registers = self.constant(i64::from(op == Apply));
                self.checked_host(Service::PushReturn, return_address, save_registers);
                self.builder.ins().jump(self.blocks[a as usize], &[]);
            }
            Ret => {
                let zero = self.constant(0);
                let address = self.checked_host(Service::PopReturn, zero, zero);
                self.builder.ins().jump(self.return_to, &[address.into()]);
            }
            Write | Diagnostic | Store => {
                let first = self.read_register(a);
                if op == Write {
                    self.checked_host(Service::Write, first, first);
                } else if op == Diagnostic {
                    self.checked_host(Service::Diagnostic, first, first);
                } else {
                    let second = self.read_register(b);
                    self.checked_host(Service::Store, first, second);
                }
                self.builder.ins().jump(next, &[]);
            }
            Lit | Mov | Add | Sub | Mul | Div | Rem | Eq | Lt | Read | Load => {
                let value = self.result(op, b, c);
                self.builder.ins().store(
                    MemFlagsData::trusted(),
                    value,
                    self.registers,
                    8 * a as i32,
                );
                self.builder.ins().jump(next, &[]);
            }
        }
    }

    fn result(&mut self, op: Op, b: u32, c: u32) -> Value {
        use Op::*;

        match op {
            Lit => self.constant(i64::from(b)),
            Mov => self.read_register(b),
            Read => {
                let zero = self.constant(0);
                self.call_host(Service::Read, zero, zero)
            }
            Load => {
                let index = self.read_register(b);
                self.checked_host(Service::Load, index, index)
            }
            Add | Sub | Mul | Div | Rem | Eq | Lt => {
                let left = self.read_register(b);
                let right = self.read_register(c);
                match op {
                    Add => self.builder.ins().iadd(left, right),
                    Sub => self.builder.ins().isub(left, right),
                    Mul => self.builder.ins().imul(left, right),
                    Div => self.checked_host(Service::Div, left, right),
                    Rem => self.checked_host(Service::Rem, left, right),
                    Eq | Lt => {
                        let compare = if op == Eq {
                            IntCC::Equal
                        } else {
                            IntCC::SignedLessThan
                        };
                        let result = self.builder.ins().icmp(compare, left, right);
                        self.builder.ins().uextend(types::I64, result)
                    }
                    _ => unreachable!(),
                }
            }
            _ => unreachable!(),
        }
    }

    fn constant(&mut self, value: i64) -> Value {
        self.builder.ins().iconst(types::I64, value)
    }

    fn read_register(&mut self, register: u32) -> Value {
        self.builder.ins().load(
            types::I64,
            MemFlagsData::trusted(),
            self.registers,
            8 * register as i32,
        )
    }

    fn call_host(&mut self, service: Service, first: Value, second: Value) -> Value {
        let service = self.constant(service as i64);
        let call = self.builder.ins().call(
            self.host_call,
            &[self.host, self.registers, service, first, second],
        );
        self.builder.inst_results(call)[0]
    }

    fn checked_host(&mut self, service: Service, first: Value, second: Value) -> Value {
        let value = self.call_host(service, first, second);
        let failed = self
            .builder
            .ins()
            .load(types::I64, MemFlagsData::trusted(), self.host, 0);
        let resume = self.builder.create_block();
        self.builder
            .ins()
            .brif(failed, self.failed, &[], resume, &[]);
        self.builder.switch_to_block(resume);
        value
    }
}

#[derive(Clone, Copy)]
#[repr(i64)]
enum Service {
    Read,
    Write,
    Load,
    Store,
    Div,
    Rem,
    PushReturn,
    PopReturn,
    Fail,
    FellOff,
    Diagnostic,
}

#[repr(C)]
struct Host<'a> {
    failed: i64,
    error: Option<&'static str>,
    input: &'a [u8],
    cursor: usize,
    output: Vec<u8>,
    memory: Vec<i64>,
    calls: Vec<ReturnFrame>,
}

struct ReturnFrame {
    address: i64,
    registers: Option<[i64; REGISTERS]>,
}

impl<'a> Host<'a> {
    fn new(input: &'a [u8]) -> Self {
        Self {
            failed: 0,
            error: None,
            input,
            cursor: 0,
            output: Vec::new(),
            memory: Vec::new(),
            calls: Vec::new(),
        }
    }

    fn service(
        &mut self,
        registers: &mut [i64; REGISTERS],
        service: i64,
        first: i64,
        second: i64,
    ) -> Result<i64, &'static str> {
        use Service::*;

        const SERVICES: [Service; 11] = [
            Read, Write, Load, Store, Div, Rem, PushReturn, PopReturn, Fail, FellOff, Diagnostic,
        ];
        match *SERVICES
            .get(service as usize)
            .ok_or("unknown host service")?
        {
            Read => {
                let Some(&byte) = self.input.get(self.cursor) else {
                    return Ok(-1);
                };
                self.cursor += 1;
                Ok(i64::from(byte))
            }
            Write => {
                self.output
                    .push(u8::try_from(first).map_err(|_| "write expects a byte in 0..256")?);
                Ok(0)
            }
            Diagnostic => {
                let byte = u8::try_from(first).map_err(|_| "write expects a byte in 0..256")?;
                io::stderr()
                    .lock()
                    .write_all(&[byte])
                    .map_err(|_| "cannot write stderr")?;
                Ok(0)
            }
            Load => Ok(*self.memory.get(memory_index(first)?).unwrap_or(&0)),
            Store => {
                let index = memory_index(first)?;
                if index >= self.memory.len() {
                    self.memory.resize(index + 1, 0);
                }
                self.memory[index] = second;
                Ok(0)
            }
            Div => first
                .checked_div(second)
                .ok_or("division by zero or overflow"),
            Rem => first
                .checked_rem(second)
                .ok_or("remainder by zero or overflow"),
            PushReturn if self.calls.len() == CALL_DEPTH => Err("call stack overflow"),
            PushReturn => {
                let saved = if second != 0 { Some(*registers) } else { None };
                self.calls.push(ReturnFrame {
                    address: first,
                    registers: saved,
                });
                Ok(0)
            }
            PopReturn => {
                let frame = self.calls.pop().ok_or("return with an empty call stack")?;
                if let Some(saved) = frame.registers {
                    registers[1..].copy_from_slice(&saved[1..]);
                }
                Ok(frame.address)
            }
            Fail => Err("program rejected its input (fail)"),
            FellOff => Err("execution reached the end without halt"),
        }
    }
}

fn memory_index(value: i64) -> Result<usize, &'static str> {
    if (0..MEMORY_WORDS as i64).contains(&value) {
        Ok(value as usize)
    } else {
        Err("memory address out of range")
    }
}

unsafe extern "C" fn host_service(
    host: *mut Host<'_>,
    registers: *mut [i64; REGISTERS],
    service: i64,
    first: i64,
    second: i64,
) -> i64 {
    // SAFETY: Only native entries generated by `run` call this function. The
    // pointers refer to the two distinct, live arguments passed to that entry.
    let host = unsafe { &mut *host };
    let registers = unsafe { &mut *registers };
    match host.service(registers, service, first, second) {
        Ok(value) => value,
        Err(error) => {
            host.failed = 1;
            host.error = Some(error);
            0
        }
    }
}
