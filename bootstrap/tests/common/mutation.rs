pub trait SourceMutation {
    fn replace_source(&self, from: &str, to: &str) -> String;
}

impl SourceMutation for str {
    #[track_caller]
    fn replace_source(&self, from: &str, to: &str) -> String {
        let source = self.replace("\r\n", "\n");
        let from = from.replace("\r\n", "\n");
        assert!(
            !from.is_empty() && source.contains(&from),
            "source mutation did not match: {from:?}"
        );
        let mutated = source.replace(&from, &to.replace("\r\n", "\n"));
        assert_ne!(
            source, mutated,
            "source mutation left the program unchanged"
        );
        mutated
    }
}
