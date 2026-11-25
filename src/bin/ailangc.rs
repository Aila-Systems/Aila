use std::ffi::OsString;
use std::fs;
use std::io::{self, Read, Write};
use std::path::Path;
use std::process::ExitCode;

use ailang::{InputFormat, compile_executable};

const USAGE: &str = "Usage: ailangc [--core|--bytecode] <source|-> -o <executable|->";

fn main() -> ExitCode {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    match execute(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(2)
        }
    }
}

fn execute(args: &[OsString]) -> Result<(), String> {
    let (format, args) = match args {
        [flag, rest @ ..] if flag == "--core" => (InputFormat::Core, rest),
        [flag, rest @ ..] if flag == "--bytecode" => (InputFormat::Bytecode, rest),
        [flag] if flag == "--help" || flag == "-h" => {
            println!("{USAGE}");
            return Ok(());
        }
        _ => (InputFormat::Script, args),
    };
    let [source, flag, target] = args else {
        return Err(USAGE.into());
    };
    if flag != "-o" {
        return Err(USAGE.into());
    }
    let input = if source == "-" {
        let mut input = Vec::new();
        io::stdin()
            .lock()
            .read_to_end(&mut input)
            .map_err(|error| format!("stdin: {error}"))?;
        input
    } else {
        fs::read(source).map_err(|error| format!("{}: {error}", Path::new(source).display()))?
    };
    if source != "-"
        && target != "-"
        && let (Ok(source), Ok(target)) = (fs::canonicalize(source), fs::canonicalize(target))
        && source == target
    {
        return Err("source and output refer to the same file".into());
    }

    let image = compile_executable(&input, format)
        .map_err(|error| format!("{}:{error}", Path::new(source).display()))?;
    if target == "-" {
        io::stdout()
            .lock()
            .write_all(&image)
            .map_err(|error| format!("stdout: {error}"))
    } else {
        let path = Path::new(target);
        write_image(path, &image).map_err(|error| format!("{}: {error}", path.display()))
    }
}

fn write_image(target: &Path, image: &[u8]) -> io::Result<()> {
    let parent = target.parent().unwrap_or(Path::new("."));
    let filename = target
        .file_name()
        .ok_or_else(|| io::Error::other("expected an output filename"))?;
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o755);
    }
    for attempt in 0..100 {
        let mut name = OsString::from(".");
        name.push(filename);
        name.push(format!(".{}.{attempt}.tmp", std::process::id()));
        let temporary = parent.join(name);
        let mut file = match options.open(&temporary) {
            Ok(file) => file,
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        };
        let result = file.write_all(image).and_then(|()| file.sync_all());
        drop(file);
        let result = result.and_then(|()| fs::rename(&temporary, target));
        if result.is_err() {
            let _ = fs::remove_file(temporary);
        }
        return result;
    }
    Err(io::Error::other("cannot reserve an output file"))
}
