use std::fmt;

use crate::jit::CompiledProgram;
use crate::source::Source;

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Time(i64);

impl Time {
    fn parse(text: &str) -> Option<Self> {
        let (hours, minutes) = text.split_once(':')?;
        let read_part = |part: &str| {
            if part.len() == 2 && part.bytes().all(|byte| byte.is_ascii_digit()) {
                part.parse::<i64>().ok()
            } else {
                None
            }
        };
        let hours = read_part(hours)?;
        let minutes = read_part(minutes)?;
        (hours < 24 && minutes < 60).then_some(Self(hours * 60 + minutes))
    }

    pub fn minutes(self) -> i64 {
        self.0
    }
}

impl fmt::Display for Time {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "{:02}:{:02}", self.0 / 60, self.0 % 60)
    }
}

#[derive(PartialEq, Eq)]
pub struct Packet {
    pub measured_at: Time,
    pub received_at: Time,
    pub position: String,
}

impl fmt::Display for Packet {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            formatter,
            "{} {} {}",
            self.measured_at, self.received_at, self.position
        )
    }
}

pub fn parse_trace(name: &str, input: &str) -> Result<Vec<Packet>, String> {
    let mut source = Source::new(name, input);
    let mut packets = Vec::new();
    while let Some((line, text)) = source.next_line() {
        let words: Vec<_> = text.split_whitespace().collect();
        let [measured_at, received_at, position] = words.as_slice() else {
            return Err(source.error(
                line,
                "expected: <measured HH:MM> <received HH:MM> <position>",
            ));
        };
        let read_time = |value| {
            Time::parse(value).ok_or_else(|| {
                source.error(line, &format!("invalid time `{value}`, expected HH:MM"))
            })
        };
        packets.push(Packet {
            measured_at: read_time(measured_at)?,
            received_at: read_time(received_at)?,
            position: (*position).to_owned(),
        });
    }
    if packets.is_empty() {
        return Err(source.error(1, "expected at least one packet"));
    }
    Ok(packets)
}

pub struct Step<'a> {
    pub packet: &'a Packet,
    pub before: Option<&'a Packet>,
    pub after: &'a Packet,
    pub applied: bool,
}

impl Step<'_> {
    pub fn action(&self) -> &'static str {
        if self.before.is_none() {
            "initial position"
        } else if self.applied {
            "updated"
        } else {
            "ignored"
        }
    }
}

pub fn replay<'a>(program: &CompiledProgram, packets: &'a [Packet]) -> Vec<Step<'a>> {
    let mut position = None;
    let mut steps = Vec::with_capacity(packets.len());
    for packet in packets {
        let before = position;
        let (after, applied) = match before {
            Some(current) if !program.matches(packet, current) => (current, false),
            _ => (packet, true),
        };
        steps.push(Step {
            packet,
            before,
            after,
            applied,
        });
        position = Some(after);
    }
    steps
}
