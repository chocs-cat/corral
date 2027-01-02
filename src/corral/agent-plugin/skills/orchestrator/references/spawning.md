# Spawning details: quoting and self-reporting

## Quoting and prompt delivery

Write the task in single quotes, without apostrophes, so that the shell runs
nothing in it. Text that starts with `-` must be passed as `--prompt=TEXT`
(`--prompt='-v is the verbose flag; document it'`), or the CLI reads it as an
option. The text is sent exactly as written: a slash command goes with no space
before it (`'/review'`), because Codex takes one after a space for plain text,
and text starting with `!` runs as a shell command.

`prompted: true` means delivered, not started. A mistyped command starts
nothing, and one in a long or multi-line prompt may arrive as plain text. After
sending a command, read the pane to see that it ran.

A different task per agent means one `corral tab` command per agent.

## Agents report their own numbers, except on Codex

When a task is likely to get an issue or a pull request you can't name yet, add
the command for that, before the line about the rules file, to run in the
agent's own shell (no pane id: it reports on itself), and say to carry on if it
fails:

```sh
corral crew report --issue 149 --json   # the issue it picked or filed
corral crew report --pr 168 --json      # the pull request it opened
```

For example: "Once the pull request is open, run `corral crew report --pr
NUMBER --json` with its number. If that fails, carry on without it. First read
/full/path/to/rules.md and follow it throughout." Give the line about a pull
request only to an agent the user has allowed to open one. It never grants
that: *What stays with the user* still decides.

Never give the command to a Codex agent (`tool` is `codex` in `corral models
--json`): its sandbox keeps it from herdr, so it would fail, or stop to ask for
approval. Ask it to name the issue and the pull request in its closing message
instead, and report them yourself when you read it (*Keep corral's record*).

An Antigravity CLI agent (`tool` is `agy`) gets the command like a Claude Code
one, with the same "if that fails, carry on without it" line. Its terminal
sandbox can still keep a command from herdr's socket: in `accept-edits` mode it
asks for permission to run outside the sandbox, and when the sandbox can't be
bypassed (such as `--sandbox`) the command fails. When an `agy` worker couldn't
report its numbers, report them yourself from its closing message.
