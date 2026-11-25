mod core;
mod jit;
mod lang;
mod replay;
mod source;

use std::fs;
use std::process::ExitCode;

use jit::CompiledProgram;
use lang::{Clause, Program};
use replay::Step;

const USAGE: &str = "Usage:
  ailang run <script.ail> [--input <file|->]
  ailang compile <script.ail> <program.alc>
  ailang run <program.ail> <trace>
  ailang compare <baseline.ail> <candidate.ail> <trace>";

fn main() -> ExitCode {
    let args: Vec<_> = std::env::args().skip(1).collect();
    match execute(&args) {
        Ok(violation) => ExitCode::from(u8::from(violation)),
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(2)
        }
    }
}

fn execute(args: &[String]) -> Result<bool, String> {
    match args {
        [help] if help == "--help" || help == "-h" => {
            println!("{USAGE}\n{}", core::USAGE);
            Ok(false)
        }
        [command, rest @ ..] if command == "core" => core::execute(rest).map(|()| false),
        [command, path] if command == "run" => core::run_script(path, None).map(|()| false),
        [command, path, flag, input] if command == "run" && flag == "--input" => {
            core::run_script(path, Some(input)).map(|()| false)
        }
        [command, _, flag] if command == "run" && flag == "--input" => {
            Err("--input requires a file path or `-` for stdin".into())
        }
        [command, path, output] if command == "compile" => {
            core::compile_script(path, output).map(|()| false)
        }
        [command, path, trace] if command == "run" => run(path, trace),
        [command, baseline, candidate, trace] if command == "compare" => {
            compare(baseline, candidate, trace)
        }
        _ => Err(format!("{USAGE}\n{}", core::USAGE)),
    }
}

fn run(path: &str, trace: &str) -> Result<bool, String> {
    let (program, compiled) = load_program(path)?;
    let packets = replay::parse_trace(trace, &read(trace)?)?;
    let steps = replay::replay(&compiled, &packets);
    println!("AILang JIT replay: {path}");
    for (index, step) in steps.iter().enumerate() {
        println!(
            "  event {}: {} -> {} ({})",
            index + 1,
            step.packet,
            step.after,
            step.action()
        );
    }
    Ok(report_property(
        "program",
        &program.property,
        &compiled,
        &steps,
    ))
}

fn compare(baseline: &str, candidate: &str, trace: &str) -> Result<bool, String> {
    let (old, old_compiled) = load_program(baseline)?;
    let (new, new_compiled) = load_program(candidate)?;
    let packets = replay::parse_trace(trace, &read(trace)?)?;
    let before = replay::replay(&old_compiled, &packets);
    let after = replay::replay(&new_compiled, &packets);

    println!("AILang JIT comparison: {baseline} -> {candidate}");
    if !old.rule.same_as(&new.rule) {
        println!("Rule changed (writes position):");
        println!("  baseline  {}: {}", old.rule.name, old.rule.source);
        println!("  candidate {}: {}", new.rule.name, new.rule.source);
    }
    if let Some((index, (old, new))) = before
        .iter()
        .zip(&after)
        .enumerate()
        .find(|(_, (old, new))| old.applied != new.applied || old.after != new.after)
    {
        println!(
            "First behavioral difference at event {}: {}",
            index + 1,
            new.packet
        );
        println!("  baseline:  {} ({})", old.after, old.action());
        println!("  candidate: {} ({})", new.after, new.action());
    } else {
        println!("No behavioral difference observed on this trace.");
    }

    report_property("baseline", &old.property, &old_compiled, &before);
    let mut violation = report_property("candidate", &old.property, &old_compiled, &after);
    if !old.property.same_as(&new.property) {
        println!("Property changed. The baseline property was also checked on the candidate.");
        violation |= report_property("candidate", &new.property, &new_compiled, &after);
    }
    Ok(violation)
}

fn report_property(
    label: &str,
    property: &Clause,
    compiled: &CompiledProgram,
    steps: &[Step<'_>],
) -> bool {
    let mut checked = 0;
    for (index, step) in steps.iter().enumerate() {
        let Some(before) = step.before else { continue };
        if !compiled.preserves_property(step.packet, before, step.after) {
            println!(
                "{label}: {} VIOLATED at event {} ({})",
                property.name,
                index + 1,
                property.source
            );
            println!("  position before: {before}");
            println!("  position after:  {}", step.after);
            println!("  replay prefix (measured_at received_at position):");
            for step in &steps[..=index] {
                println!("  {}", step.packet);
            }
            return true;
        }
        checked += 1;
    }
    if checked == 0 {
        println!(
            "{label}: {} NOT CHECKED (no transition after initialization)",
            property.name
        );
    } else {
        println!(
            "{label}: {} PASSED ON TRACE ({checked} checked)",
            property.name
        );
    }
    false
}

fn load_program(path: &str) -> Result<(Program, CompiledProgram), String> {
    let program = Program::parse(path, &read(path)?)?;
    let compiled =
        CompiledProgram::compile(&program).map_err(|error| format!("{path}: JIT: {error}"))?;
    Ok((program, compiled))
}

fn read(path: &str) -> Result<String, String> {
    fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))
}
