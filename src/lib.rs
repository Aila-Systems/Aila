mod cli;
mod core;
mod jit;
mod lang;
mod replay;
mod source;

pub use cli::execute;

pub enum InputFormat {
    Script,
    Core,
    Bytecode,
}

pub fn compile_executable(input: &[u8], format: InputFormat) -> Result<Vec<u8>, String> {
    core::executable(input, format)
}
