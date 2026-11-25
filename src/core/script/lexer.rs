use std::iter::Peekable;
use std::str::Chars;

#[derive(Clone, Copy, Debug)]
pub(super) struct Span {
    line: usize,
    column: usize,
}

impl Span {
    pub fn error(self, message: impl std::fmt::Display) -> String {
        format!("{}:{}: {message}", self.line, self.column)
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Symbol {
    LeftParen,
    RightParen,
    LeftBrace,
    RightBrace,
    LeftBracket,
    RightBracket,
    Semicolon,
    Comma,
    Assign,
    Plus,
    Minus,
    Star,
    Slash,
    Percent,
    Bang,
    Equal,
    NotEqual,
    Less,
    LessEqual,
    Greater,
    GreaterEqual,
    And,
    Or,
}

#[derive(Clone)]
pub(super) enum Kind {
    Word(String),
    Number(u32),
    Text(String),
    Symbol(Symbol),
    End,
}

#[derive(Clone)]
pub(super) struct Token {
    pub kind: Kind,
    pub span: Span,
}

pub(super) fn tokenize(input: &str) -> Result<Vec<Token>, String> {
    let mut cursor = Cursor {
        chars: input.chars().peekable(),
        span: Span { line: 1, column: 1 },
    };
    let mut tokens = Vec::new();
    loop {
        let span = cursor.span;
        let Some(ch) = cursor.next() else {
            tokens.push(Token {
                kind: Kind::End,
                span,
            });
            return Ok(tokens);
        };
        let kind = match ch {
            ch if ch.is_whitespace() => continue,
            '/' if cursor.take('/') => {
                while cursor.next().is_some_and(|ch| ch != '\n') {}
                continue;
            }
            '/' if cursor.take('*') => {
                loop {
                    match cursor.next() {
                        Some('*') if cursor.take('/') => break,
                        Some(_) => {}
                        None => return Err(span.error("unterminated block comment")),
                    }
                }
                continue;
            }
            '0'..='9' => Kind::Number(cursor.number(ch, span)?),
            'a'..='z' | 'A'..='Z' | '_' | '$' => {
                let mut word = ch.to_string();
                while cursor
                    .peek()
                    .is_some_and(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '_' | '$'))
                {
                    word.push(cursor.next().unwrap());
                }
                Kind::Word(word)
            }
            '"' | '\'' => Kind::Text(cursor.string(ch, span)?),
            ch => Kind::Symbol(
                cursor
                    .symbol(ch)
                    .ok_or_else(|| span.error(format!("unexpected character {ch:?}")))?,
            ),
        };
        tokens.push(Token { kind, span });
    }
}

struct Cursor<'a> {
    chars: Peekable<Chars<'a>>,
    span: Span,
}

impl Cursor<'_> {
    fn number(&mut self, first: char, start: Span) -> Result<u32, String> {
        let (radix, mut digits) = if first == '0' && (self.take('x') || self.take('X')) {
            (16, String::new())
        } else {
            (10, first.to_string())
        };
        while self.peek().is_some_and(|ch| ch.is_digit(radix)) {
            digits.push(self.next().unwrap());
        }
        if digits.is_empty() {
            return Err(start.error("hexadecimal literal requires a digit"));
        }
        u32::from_str_radix(&digits, radix)
            .map_err(|_| start.error("integer literal exceeds 4294967295"))
    }

    fn peek(&mut self) -> Option<char> {
        self.chars.peek().copied()
    }

    fn next(&mut self) -> Option<char> {
        let ch = self.chars.next()?;
        if ch == '\n' {
            self.span.line += 1;
            self.span.column = 1;
        } else {
            self.span.column += 1;
        }
        Some(ch)
    }

    fn take(&mut self, expected: char) -> bool {
        if self.peek() == Some(expected) {
            self.next();
            true
        } else {
            false
        }
    }

    fn string(&mut self, quote: char, start: Span) -> Result<String, String> {
        let mut value = String::new();
        loop {
            let span = self.span;
            match self.next() {
                Some(ch) if ch == quote => return Ok(value),
                Some('\\') => match self.next() {
                    Some('n') => value.push('\n'),
                    Some('r') => value.push('\r'),
                    Some('t') => value.push('\t'),
                    Some('0') => value.push('\0'),
                    Some(ch @ ('\\' | '\'' | '"')) => value.push(ch),
                    _ => return Err(span.error("invalid string escape")),
                },
                Some('\n' | '\r') | None => return Err(start.error("unterminated string")),
                Some(ch) => value.push(ch),
            }
        }
    }

    fn symbol(&mut self, ch: char) -> Option<Symbol> {
        use Symbol::*;
        Some(match ch {
            '(' => LeftParen,
            ')' => RightParen,
            '{' => LeftBrace,
            '}' => RightBrace,
            '[' => LeftBracket,
            ']' => RightBracket,
            ';' => Semicolon,
            ',' => Comma,
            '+' => Plus,
            '-' => Minus,
            '*' => Star,
            '/' => Slash,
            '%' => Percent,
            '=' if self.take('=') => {
                self.take('=');
                Equal
            }
            '!' if self.take('=') => {
                self.take('=');
                NotEqual
            }
            '=' => Assign,
            '!' => Bang,
            '<' if self.take('=') => LessEqual,
            '>' if self.take('=') => GreaterEqual,
            '<' => Less,
            '>' => Greater,
            '&' if self.take('&') => And,
            '|' if self.take('|') => Or,
            _ => return None,
        })
    }
}
