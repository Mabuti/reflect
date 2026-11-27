# HANDOFF-TO-DEVS (fixture)

An ordinary project document that merely matches the `HANDOFF-*.md` filename shape. It carries no
heading about current state, next action, open decisions, where work was left, left off, or held
in reserve — so C's heading test must NOT treat it as a handoff-shaped store file. It should never
be merged into HANDOFF.md, and `detect` must report `bare` with evidence naming this file as a
"documents present, no store" case, not `other`.

Setup instructions for new developers go here in the real version of this file.
