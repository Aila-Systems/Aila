pub struct Source<'a> {
    name: &'a str,
    lines: std::iter::Enumerate<std::str::Lines<'a>>,
}

impl<'a> Source<'a> {
    pub fn new(name: &'a str, text: &'a str) -> Self {
        Self {
            name,
            lines: text.lines().enumerate(),
        }
    }

    pub fn next_line(&mut self) -> Option<(usize, &'a str)> {
        self.lines.find_map(|(line, text)| {
            let text = text.split('#').next().unwrap_or_default().trim();
            (!text.is_empty()).then_some((line + 1, text))
        })
    }

    pub fn next(&mut self, expected: &str) -> Result<(usize, &'a str), String> {
        self.next_line()
            .ok_or_else(|| format!("{}: expected {expected}, found end of file", self.name))
    }

    pub fn error(&self, line: usize, message: &str) -> String {
        format!("{}:{line}: {message}", self.name)
    }
}
