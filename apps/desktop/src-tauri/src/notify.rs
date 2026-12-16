//! Native notifications for work that finished while the window was in the background
//! (ADR-029). Plain text only, cut to the lengths in docs/architecture/desktop.md §2.

pub const MAX_TITLE_CHARS: usize = 80;
pub const MAX_BODY_CHARS: usize = 240;

/// Removes control characters and cuts the text to `limit` characters, ending with "…" when
/// it was cut.
pub fn plain_text(text: &str, limit: usize) -> String {
    let clean: String = text
        .chars()
        .map(|character| {
            if character.is_control() {
                ' '
            } else {
                character
            }
        })
        .collect();
    let clean = clean.trim();
    if clean.chars().count() <= limit {
        return clean.to_owned();
    }
    let mut cut: String = clean.chars().take(limit.saturating_sub(1)).collect();
    cut = cut.trim_end().to_owned();
    cut.push('…');
    cut
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_is_plain_and_cut_to_the_limit() {
        assert_eq!(
            plain_text("  Ingestion finished\n", MAX_TITLE_CHARS),
            "Ingestion finished"
        );
        assert_eq!(plain_text("a\u{7}b", 10), "a b");
        let long = "word ".repeat(100);
        let cut = plain_text(&long, MAX_BODY_CHARS);
        assert_eq!(cut.chars().count(), MAX_BODY_CHARS);
        assert!(cut.ends_with('…'));
        assert_eq!(plain_text("", 10), "");
    }
}
