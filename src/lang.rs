use crate::source::Source;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Field {
    PacketMeasured,
    PacketReceived,
    BeforeMeasured,
    BeforeReceived,
    AfterMeasured,
    AfterReceived,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Comparison {
    Greater,
    GreaterOrEqual,
    Less,
    LessOrEqual,
    Equal,
    NotEqual,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Predicate {
    pub left: Field,
    pub comparison: Comparison,
    pub right: Field,
}

pub struct Clause {
    pub name: String,
    pub source: String,
    pub predicate: Predicate,
}

impl Clause {
    pub fn same_as(&self, other: &Self) -> bool {
        self.name == other.name && self.predicate == other.predicate
    }
}

pub struct Program {
    pub rule: Clause,
    pub property: Clause,
}

impl Program {
    pub fn parse(name: &str, input: &str) -> Result<Self, String> {
        let mut source = Source::new(name, input);
        let rule_name = header(&mut source, "rule")?;
        let rule = clause(&mut source, rule_name, "given")?;
        let (line, text) = source.next("`replace position with packet`")?;
        if !text
            .split_whitespace()
            .eq(["replace", "position", "with", "packet"])
        {
            return Err(source.error(line, "expected `replace position with packet`"));
        }
        let property_name = header(&mut source, "property")?;
        let property = clause(&mut source, property_name, "require")?;
        if let Some((line, _)) = source.next_line() {
            return Err(source.error(line, "expected end of program"));
        }
        Ok(Self { rule, property })
    }
}

fn header(source: &mut Source<'_>, kind: &str) -> Result<String, String> {
    let expected = format!("`{kind} <name> on Packet`");
    let (line, text) = source.next(&expected)?;
    let words: Vec<_> = text.split_whitespace().collect();
    if let [keyword, name, "on", "Packet"] = words.as_slice()
        && *keyword == kind
        && is_identifier(name)
    {
        return Ok((*name).to_owned());
    }
    Err(source.error(line, &format!("expected {expected}")))
}

fn is_identifier(text: &str) -> bool {
    let mut bytes = text.bytes();
    bytes
        .next()
        .is_some_and(|b| b.is_ascii_alphabetic() || b == b'_')
        && bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn clause(source: &mut Source<'_>, name: String, kind: &str) -> Result<Clause, String> {
    let expected = format!("`{kind} <time field> <comparison> <time field>`");
    let (line, text) = source.next(&expected)?;
    let words: Vec<_> = text.split_whitespace().collect();
    let [keyword, left, operator, right] = words.as_slice() else {
        return Err(source.error(line, &format!("expected {expected}")));
    };
    if *keyword != kind {
        return Err(source.error(line, &format!("expected {expected}")));
    }
    let comparison = match *operator {
        ">" => Comparison::Greater,
        ">=" => Comparison::GreaterOrEqual,
        "<" => Comparison::Less,
        "<=" => Comparison::LessOrEqual,
        "==" => Comparison::Equal,
        "!=" => Comparison::NotEqual,
        _ => return Err(source.error(line, &format!("unknown comparison `{operator}`"))),
    };
    let field = |text: &str| {
        let property = kind == "require";
        match (text, property) {
            ("packet.measured_at", _) => Ok(Field::PacketMeasured),
            ("packet.received_at", _) => Ok(Field::PacketReceived),
            ("position.measured_at", false) | ("before.measured_at", true) => {
                Ok(Field::BeforeMeasured)
            }
            ("position.received_at", false) | ("before.received_at", true) => {
                Ok(Field::BeforeReceived)
            }
            ("after.measured_at", true) => Ok(Field::AfterMeasured),
            ("after.received_at", true) => Ok(Field::AfterReceived),
            _ => Err(source.error(line, &format!("field `{text}` is unavailable in `{kind}`"))),
        }
    };
    Ok(Clause {
        name,
        source: format!("{left} {operator} {right}"),
        predicate: Predicate {
            left: field(left)?,
            comparison,
            right: field(right)?,
        },
    })
}
