use cranelift_codegen::ir::{AbiParam, InstBuilder, UserFuncName, condcodes::IntCC, types};
use cranelift_frontend::{FunctionBuilder, FunctionBuilderContext};
use cranelift_jit::{JITBuilder, JITModule};
use cranelift_module::{FuncId, Linkage, Module, ModuleError, default_libcall_names};

use crate::lang::{Comparison, Field, Predicate, Program};
use crate::replay::Packet;

type NativePredicate = extern "C" fn(i64, i64, i64, i64, i64, i64) -> u64;
type JitResult<T> = Result<T, Box<ModuleError>>;

pub struct CompiledProgram {
    _memory: CodeMemory,
    rule: NativePredicate,
    property: NativePredicate,
}

impl CompiledProgram {
    pub fn compile(program: &Program) -> JitResult<Self> {
        let mut memory = CodeMemory::new(JITModule::new(JITBuilder::new(default_libcall_names())?));
        let module = memory.module_mut();
        let rule = define_predicate(module, "rule", program.rule.predicate)?;
        let property = define_predicate(module, "property", program.property.predicate)?;
        module.finalize_definitions()?;

        // SAFETY: Both finalized definitions have the native ABI and signature
        // of NativePredicate. Their addresses stay private and are used only
        // while this CompiledProgram owns the module.
        let (rule, property) = unsafe {
            (
                std::mem::transmute::<*const u8, NativePredicate>(
                    module.get_finalized_function(rule),
                ),
                std::mem::transmute::<*const u8, NativePredicate>(
                    module.get_finalized_function(property),
                ),
            )
        };
        Ok(Self {
            _memory: memory,
            rule,
            property,
        })
    }

    pub fn matches(&self, packet: &Packet, position: &Packet) -> bool {
        // The rule cannot access the `after` fields. All arguments are still
        // supplied so both predicates use the same calling convention.
        evaluate(self.rule, packet, position, position)
    }

    pub fn preserves_property(&self, packet: &Packet, before: &Packet, after: &Packet) -> bool {
        evaluate(self.property, packet, before, after)
    }
}

pub(crate) struct CodeMemory(Option<JITModule>);

impl CodeMemory {
    pub(crate) fn new(module: JITModule) -> Self {
        Self(Some(module))
    }

    pub(crate) fn module_mut(&mut self) -> &mut JITModule {
        self.0
            .as_mut()
            .expect("module is live until CodeMemory is dropped")
    }
}

impl Drop for CodeMemory {
    fn drop(&mut self) {
        if let Some(module) = self.0.take() {
            // SAFETY: The two JIT runners keep every function pointer private
            // and call the generated code synchronously within this lifetime.
            unsafe { module.free_memory() };
        }
    }
}

fn evaluate(predicate: NativePredicate, packet: &Packet, before: &Packet, after: &Packet) -> bool {
    predicate(
        packet.measured_at.minutes(),
        packet.received_at.minutes(),
        before.measured_at.minutes(),
        before.received_at.minutes(),
        after.measured_at.minutes(),
        after.received_at.minutes(),
    ) != 0
}

fn define_predicate(module: &mut JITModule, name: &str, predicate: Predicate) -> JitResult<FuncId> {
    let mut context = module.make_context();
    context
        .func
        .signature
        .params
        .extend((0..6).map(|_| AbiParam::new(types::I64)));
    context
        .func
        .signature
        .returns
        .push(AbiParam::new(types::I64));
    let id = module.declare_function(name, Linkage::Local, &context.func.signature)?;
    context.func.name = UserFuncName::user(0, id.as_u32());

    let mut builder_context = FunctionBuilderContext::new();
    let mut builder = FunctionBuilder::new(&mut context.func, &mut builder_context);
    let entry = builder.create_block();
    builder.append_block_params_for_function_params(entry);
    builder.switch_to_block(entry);
    let args = builder.block_params(entry);
    let left = args[argument(predicate.left)];
    let right = args[argument(predicate.right)];
    let condition = match predicate.comparison {
        Comparison::Greater => IntCC::SignedGreaterThan,
        Comparison::GreaterOrEqual => IntCC::SignedGreaterThanOrEqual,
        Comparison::Less => IntCC::SignedLessThan,
        Comparison::LessOrEqual => IntCC::SignedLessThanOrEqual,
        Comparison::Equal => IntCC::Equal,
        Comparison::NotEqual => IntCC::NotEqual,
    };
    let result = builder.ins().icmp(condition, left, right);
    let result = builder.ins().uextend(types::I64, result);
    builder.ins().return_(&[result]);
    builder.seal_block(entry);
    builder.finalize(module.target_config());

    module.define_function(id, &mut context)?;
    Ok(id)
}

fn argument(field: Field) -> usize {
    match field {
        Field::PacketMeasured => 0,
        Field::PacketReceived => 1,
        Field::BeforeMeasured => 2,
        Field::BeforeReceived => 3,
        Field::AfterMeasured => 4,
        Field::AfterReceived => 5,
    }
}
