use super::lexer::{Kind, Span, Symbol, Token, tokenize};

pub(super) struct Script {
    pub body: Vec<Statement>,
    pub functions: Vec<Function>,
    pub end: Span,
}

pub(super) struct Function {
    pub name: String,
    pub parameters: Vec<(String, Span)>,
    pub body: Vec<Statement>,
    pub span: Span,
}

pub(super) struct Statement {
    pub kind: StatementKind,
    pub span: Span,
}

pub(super) enum StatementKind {
    Declare {
        name: String,
        mutable: bool,
        value: Expression,
    },
    Assign {
        target: Expression,
        value: Expression,
    },
    Expression(Expression),
    Block(Vec<Statement>),
    If {
        condition: Expression,
        on_true: Vec<Statement>,
        otherwise: Option<Box<Statement>>,
    },
    While {
        condition: Expression,
        body: Vec<Statement>,
    },
    Break,
    Continue,
    Return(Option<Expression>),
}

pub(super) struct Expression {
    pub kind: ExpressionKind,
    pub span: Span,
    depth: u16,
}

pub(super) enum ExpressionKind {
    Integer(u32),
    Text(String),
    Variable(String),
    Memory(Box<Expression>),
    Call(String, Vec<Expression>),
    Unary(Symbol, Box<Expression>),
    Binary(Symbol, Box<Expression>, Box<Expression>),
}

impl Expression {
    fn new(kind: ExpressionKind, span: Span) -> Result<Self, String> {
        use ExpressionKind::*;
        let depth = 1 + match &kind {
            Memory(index) | Unary(_, index) => index.depth,
            Binary(_, left, right) => left.depth.max(right.depth),
            Call(_, arguments) => arguments.iter().map(|arg| arg.depth).max().unwrap_or(0),
            Integer(_) | Text(_) | Variable(_) => 0,
        };
        if depth > 128 {
            return Err(span.error("expression nesting limit exceeded"));
        }
        Ok(Self { kind, span, depth })
    }
}

pub(super) fn parse(text: &str) -> Result<Script, String> {
    let mut parser = Parser {
        tokens: tokenize(text)?.into_iter().peekable(),
        depth: 0,
    };
    let mut body = Vec::new();
    let mut functions = Vec::new();
    while !matches!(parser.peek().kind, Kind::End) {
        if parser.word("function") {
            functions.push(parser.function()?);
        } else {
            body.push(parser.statement()?);
        }
    }
    Ok(Script {
        body,
        functions,
        end: parser.peek().span,
    })
}

struct Parser {
    tokens: std::iter::Peekable<std::vec::IntoIter<Token>>,
    depth: usize,
}

impl Parser {
    fn function(&mut self) -> Result<Function, String> {
        let (name, span) = self.name()?;
        self.expect(Symbol::LeftParen, "`(`")?;
        let parameters = self.list(Self::name)?;
        let body = self.block()?;
        Ok(Function {
            name,
            parameters,
            body,
            span,
        })
    }

    fn block(&mut self) -> Result<Vec<Statement>, String> {
        self.expect(Symbol::LeftBrace, "`{`")?;
        let mut statements = Vec::new();
        while !self.take(Symbol::RightBrace) {
            if matches!(self.peek().kind, Kind::End) {
                return Err(self.peek().span.error("expected `}`"));
            }
            statements.push(self.statement()?);
        }
        Ok(statements)
    }

    fn statement(&mut self) -> Result<Statement, String> {
        self.nested(Self::statement_inner)
    }

    fn statement_inner(&mut self) -> Result<Statement, String> {
        use StatementKind::*;
        let span = self.peek().span;
        let kind = if self.word("let") {
            self.declare(true)?
        } else if self.word("const") {
            self.declare(false)?
        } else if self.word("if") {
            let condition = self.condition()?;
            let on_true = self.block()?;
            let otherwise = if self.word("else") {
                let span = self.peek().span;
                let branch = if self.has_word("if") {
                    self.statement()?
                } else {
                    Statement {
                        kind: Block(self.block()?),
                        span,
                    }
                };
                Some(Box::new(branch))
            } else {
                None
            };
            If {
                condition,
                on_true,
                otherwise,
            }
        } else if self.word("while") {
            While {
                condition: self.condition()?,
                body: self.block()?,
            }
        } else if self.word("break") {
            self.semicolon()?;
            Break
        } else if self.word("continue") {
            self.semicolon()?;
            Continue
        } else if self.word("return") {
            let value = if self.take(Symbol::Semicolon) {
                None
            } else {
                let value = self.expression(0)?;
                self.semicolon()?;
                Some(value)
            };
            Return(value)
        } else if self.at(Symbol::LeftBrace) {
            Block(self.block()?)
        } else {
            let left = self.expression(0)?;
            let result = if self.take(Symbol::Assign) {
                Assign {
                    target: left,
                    value: self.expression(0)?,
                }
            } else {
                Expression(left)
            };
            self.semicolon()?;
            result
        };
        Ok(Statement { span, kind })
    }

    fn declare(&mut self, mutable: bool) -> Result<StatementKind, String> {
        let (name, _) = self.name()?;
        self.expect(Symbol::Assign, "`=`")?;
        let value = self.expression(0)?;
        self.semicolon()?;
        Ok(StatementKind::Declare {
            name,
            mutable,
            value,
        })
    }

    fn condition(&mut self) -> Result<Expression, String> {
        self.expect(Symbol::LeftParen, "`(`")?;
        let expression = self.expression(0)?;
        self.expect(Symbol::RightParen, "`)`")?;
        Ok(expression)
    }

    fn expression(&mut self, minimum: u8) -> Result<Expression, String> {
        self.nested(|self_| self_.expression_inner(minimum))
    }

    fn expression_inner(&mut self, minimum: u8) -> Result<Expression, String> {
        let mut left = self.primary()?;
        while let Kind::Symbol(symbol) = self.peek().kind {
            let Some(precedence) = precedence(symbol) else {
                break;
            };
            if precedence < minimum {
                break;
            }
            let span = self.peek().span;
            self.tokens.next();
            let right = self.expression(precedence + 1)?;
            left = Expression::new(
                ExpressionKind::Binary(symbol, Box::new(left), Box::new(right)),
                span,
            )?;
        }
        Ok(left)
    }

    fn primary(&mut self) -> Result<Expression, String> {
        use ExpressionKind::*;
        let span = self.peek().span;
        if matches!(self.peek().kind, Kind::End) {
            return Err(span.error("expected an expression"));
        }
        let token = self.tokens.next().unwrap();
        let kind = match token.kind {
            Kind::Number(value) => Integer(value),
            Kind::Text(value) => Text(value),
            Kind::Word(word) if word == "true" => Integer(1),
            Kind::Word(word) if word == "false" => Integer(0),
            Kind::Word(word) if word == "memory" => {
                self.expect(Symbol::LeftBracket, "`[` after `memory`")?;
                let index = self.expression(0)?;
                self.expect(Symbol::RightBracket, "`]`")?;
                Memory(Box::new(index))
            }
            Kind::Word(word) if !is_keyword(&word) => {
                if self.take(Symbol::LeftParen) {
                    Call(word, self.list(|parser| parser.expression(0))?)
                } else {
                    Variable(word)
                }
            }
            Kind::Symbol(Symbol::LeftParen) => {
                let expression = self.expression(0)?;
                self.expect(Symbol::RightParen, "`)`")?;
                return Ok(expression);
            }
            Kind::Symbol(symbol @ (Symbol::Minus | Symbol::Bang)) => {
                Unary(symbol, Box::new(self.expression(7)?))
            }
            _ => return Err(span.error("expected an expression")),
        };
        Expression::new(kind, span)
    }

    fn list<T>(
        &mut self,
        mut item: impl FnMut(&mut Self) -> Result<T, String>,
    ) -> Result<Vec<T>, String> {
        let mut items = Vec::new();
        while !self.take(Symbol::RightParen) {
            items.push(item(self)?);
            if self.take(Symbol::RightParen) {
                break;
            }
            self.expect(Symbol::Comma, "`,` or `)`")?;
        }
        Ok(items)
    }

    fn name(&mut self) -> Result<(String, Span), String> {
        let span = self.peek().span;
        if !matches!(&self.peek().kind, Kind::Word(word) if !is_keyword(word) && !matches!(word.as_str(), "memory" | "read" | "write" | "writeError" | "fail" | "copyBytes" | "argument" | "inputFrom" | "outputTo" | "linuxIo"))
        {
            return Err(span.error("expected an identifier"));
        }
        let Kind::Word(name) = self.tokens.next().unwrap().kind else {
            unreachable!()
        };
        Ok((name, span))
    }

    fn nested<T>(
        &mut self,
        parse: impl FnOnce(&mut Self) -> Result<T, String>,
    ) -> Result<T, String> {
        if self.depth >= 128 {
            return Err(self.peek().span.error("syntax nesting limit exceeded"));
        }
        self.depth += 1;
        let result = parse(self);
        self.depth -= 1;
        result
    }

    fn peek(&mut self) -> &Token {
        self.tokens.peek().expect("lexer emits an end token")
    }

    fn has_word(&mut self, expected: &str) -> bool {
        matches!(&self.peek().kind, Kind::Word(word) if word == expected)
    }

    fn word(&mut self, expected: &str) -> bool {
        if self.has_word(expected) {
            self.tokens.next();
            true
        } else {
            false
        }
    }

    fn at(&mut self, expected: Symbol) -> bool {
        matches!(self.peek().kind, Kind::Symbol(symbol) if symbol == expected)
    }

    fn take(&mut self, expected: Symbol) -> bool {
        if self.at(expected) {
            self.tokens.next();
            true
        } else {
            false
        }
    }

    fn expect(&mut self, symbol: Symbol, expected: &str) -> Result<(), String> {
        if self.take(symbol) {
            Ok(())
        } else {
            Err(self.peek().span.error(format!("expected {expected}")))
        }
    }

    fn semicolon(&mut self) -> Result<(), String> {
        self.expect(Symbol::Semicolon, "`;`")
    }
}

fn is_keyword(word: &str) -> bool {
    matches!(
        word,
        "function"
            | "let"
            | "const"
            | "if"
            | "else"
            | "while"
            | "break"
            | "continue"
            | "return"
            | "true"
            | "false"
    )
}

fn precedence(symbol: Symbol) -> Option<u8> {
    use Symbol::*;
    Some(match symbol {
        Or => 1,
        And => 2,
        Equal | NotEqual => 3,
        Less | LessEqual | Greater | GreaterEqual => 4,
        Plus | Minus => 5,
        Star | Slash | Percent => 6,
        _ => return None,
    })
}
