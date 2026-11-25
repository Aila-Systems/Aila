use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<_> = std::env::args().skip(1).collect();
    match ailang::execute(&args) {
        Ok(violation) => ExitCode::from(u8::from(violation)),
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(2)
        }
    }
}
