use std::collections::BTreeSet;

/// Canonical source storage plus authorization inherited by a reborrow.
/// Indirect roots are caller-owned storage of a reference parameter.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Reference {
    pub local: usize,
    pub path: Vec<usize>,
    pub indirect: bool,
    pub exclusive: bool,
    pub id: usize,
    pub parents: BTreeSet<usize>,
}
