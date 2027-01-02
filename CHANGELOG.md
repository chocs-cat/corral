# Changelog

## [0.29.0](https://github.com/chocs-cat/corral/compare/v0.28.0...v0.29.0) (2027-01-02)


### Features

* install corral's agent plugin in Antigravity CLI and keep skills under 24 KB ([#338](https://github.com/chocs-cat/corral/issues/338)) ([a819b5d](https://github.com/chocs-cat/corral/commit/a819b5d454801231537852ab8ebc16ac952bfa2e))

## [0.28.0](https://github.com/chocs-cat/corral/compare/v0.27.1...v0.28.0) (2027-01-02)


### Features

* discover and cache Antigravity CLI built-in models ([#334](https://github.com/chocs-cat/corral/issues/334)) ([76fa992](https://github.com/chocs-cat/corral/commit/76fa9925466a42dc235bb6e99335f21f4ef9ceac))
* support Antigravity CLI in harnesses, settings, and upgrades ([#337](https://github.com/chocs-cat/corral/issues/337)) ([f40e7d5](https://github.com/chocs-cat/corral/commit/f40e7d5fc6bcef4bd083d2615fbfd6f06f9a8b2e))

## [0.27.1](https://github.com/chocs-cat/corral/compare/v0.27.0...v0.27.1) (2026-12-28)


### Bug Fixes

* **tui:** save the last favorites and theme before quitting ([#327](https://github.com/chocs-cat/corral/issues/327)) ([8a4c3dc](https://github.com/chocs-cat/corral/commit/8a4c3dcbc706f9adcdf65574caad350eabd4ec19)), refs [#324](https://github.com/chocs-cat/corral/issues/324)

## [0.27.0](https://github.com/chocs-cat/corral/compare/v0.26.0...v0.27.0) (2026-12-28)


### Features

* **tui:** take the look catkit-py shares, with a dark and a light theme ([#321](https://github.com/chocs-cat/corral/issues/321)) ([88bb2f6](https://github.com/chocs-cat/corral/commit/88bb2f6cc5323009658ca213f37b16aa37870c65)), refs [#319](https://github.com/chocs-cat/corral/issues/319)

## [0.26.0](https://github.com/chocs-cat/corral/compare/v0.25.0...v0.26.0) (2026-12-27)


### Features

* **tui:** refresh the open Control Center when its settings are saved ([#317](https://github.com/chocs-cat/corral/issues/317)) ([60167d2](https://github.com/chocs-cat/corral/commit/60167d25ad5609c97c490d1c97c4a8ba71eaf502))

## [0.25.0](https://github.com/chocs-cat/corral/compare/v0.24.1...v0.25.0) (2026-12-27)


### Features

* set Control Center's prefix and workspace name ([#315](https://github.com/chocs-cat/corral/issues/315)) ([638b903](https://github.com/chocs-cat/corral/commit/638b903ff5dcd233e0d84e59ad50b3790048700e))

## [0.24.1](https://github.com/chocs-cat/corral/compare/v0.24.0...v0.24.1) (2026-12-26)


### Bug Fixes

* **upgrade:** upgrade only the running install, and see an interrupted upgrade through ([#311](https://github.com/chocs-cat/corral/issues/311)) ([e9762ff](https://github.com/chocs-cat/corral/commit/e9762ff5d7b97c6194154368fb82701e130c891a)), refs [#303](https://github.com/chocs-cat/corral/issues/303)

## [0.24.0](https://github.com/chocs-cat/corral/compare/v0.23.0...v0.24.0) (2026-12-26)


### Features

* **tui:** close only inactive workspaces, and add stop and teardown ([#309](https://github.com/chocs-cat/corral/issues/309)) ([bae2b2a](https://github.com/chocs-cat/corral/commit/bae2b2a0393c25ff8b6b86018bf000e023a8d009))
* **tui:** stay in corral when opening a project, and switch with o ([#307](https://github.com/chocs-cat/corral/issues/307)) ([dbe538b](https://github.com/chocs-cat/corral/commit/dbe538b34059e0c47f0e97dfe2d35d353e9e75be))

## [0.23.0](https://github.com/chocs-cat/corral/compare/v0.22.1...v0.23.0) (2026-12-26)


### Features

* **crew:** corral crew wait says why an agent stopped ([#302](https://github.com/chocs-cat/corral/issues/302)) ([dbed5f3](https://github.com/chocs-cat/corral/commit/dbed5f3bb9adffe649d79811d8732029122eea43)), refs [#298](https://github.com/chocs-cat/corral/issues/298)


### Bug Fixes

* **plugin:** stop agents waiting for what comes after their result ([#300](https://github.com/chocs-cat/corral/issues/300)) ([e271f39](https://github.com/chocs-cat/corral/commit/e271f399269d0e99d4b3e7d6062e1cc8f553f5c9))

## [0.22.1](https://github.com/chocs-cat/corral/compare/v0.22.0...v0.22.1) (2026-12-26)


### Bug Fixes

* **tui:** keep red for blocked agents, and give the keys bar room ([#295](https://github.com/chocs-cat/corral/issues/295)) ([1658599](https://github.com/chocs-cat/corral/commit/1658599cf96906c0341264a135921201179cdab2))
* **tui:** space the shortcut keys out on every screen ([#297](https://github.com/chocs-cat/corral/issues/297)) ([0fcaf76](https://github.com/chocs-cat/corral/commit/0fcaf76d191fc7f5f9a2e6a7d1c78452bee8856c))

## [0.22.0](https://github.com/chocs-cat/corral/compare/v0.21.0...v0.22.0) (2026-12-25)


### Features

* close a session's own workspaces after its run has ended ([#292](https://github.com/chocs-cat/corral/issues/292)) ([0e26598](https://github.com/chocs-cat/corral/commit/0e265981509f965ba19be8a61e1d4a67e5c2b55c)), refs [#274](https://github.com/chocs-cat/corral/issues/274)
* show the totals over all crews on Control Center's space ([#289](https://github.com/chocs-cat/corral/issues/289)) ([2a6f3ee](https://github.com/chocs-cat/corral/commit/2a6f3ee0d200e21ca103b4a6e7e26bf522595ca0)), refs [#288](https://github.com/chocs-cat/corral/issues/288)


### Bug Fixes

* say plainly why install leaves an older herdr layout alone ([#293](https://github.com/chocs-cat/corral/issues/293)) ([15a2ce4](https://github.com/chocs-cat/corral/commit/15a2ce46758a5c25b85e1df80921594ca4c2ad7e))
* send a prompt starting with a slash as written ([#291](https://github.com/chocs-cat/corral/issues/291)) ([7bac1df](https://github.com/chocs-cat/corral/commit/7bac1df292d6c79d033d5bc3ddd4fd5cb4de0400)), refs [#280](https://github.com/chocs-cat/corral/issues/280)

## [0.21.0](https://github.com/chocs-cat/corral/compare/v0.20.0...v0.21.0) (2026-12-25)


### Features

* **cli:** read and change one setting with corral config get and set ([#278](https://github.com/chocs-cat/corral/issues/278)) ([57d9868](https://github.com/chocs-cat/corral/commit/57d98688265cbf17297fe7edebd3e9a1a0b38d9b)), refs [#9](https://github.com/chocs-cat/corral/issues/9)
* let stop and close refuse what the session didn't open, with --only-mine ([#273](https://github.com/chocs-cat/corral/issues/273)) ([c21e607](https://github.com/chocs-cat/corral/commit/c21e6073a87c6f5ec9d1c9b4c0301344776e54ef)), refs [#145](https://github.com/chocs-cat/corral/issues/145)
* offer herdr's integration for Claude Code and Codex when it is missing or outdated ([#275](https://github.com/chocs-cat/corral/issues/275)) ([d28009a](https://github.com/chocs-cat/corral/commit/d28009a420fe33a628cec03ff2a9c43506b1c02b)), refs [#144](https://github.com/chocs-cat/corral/issues/144)
* set how long a slow shell gets to start, and let --timeout cover the wait before a prompt ([#262](https://github.com/chocs-cat/corral/issues/262)) ([21139b8](https://github.com/chocs-cat/corral/commit/21139b82263ba485a2bf8ead6a1777a8d53579e0)), refs [#65](https://github.com/chocs-cat/corral/issues/65) [#122](https://github.com/chocs-cat/corral/issues/122)


### Bug Fixes

* **cli:** ignore what was typed before the plugin and herdr offers ([#277](https://github.com/chocs-cat/corral/issues/277)) ([e4bfb1f](https://github.com/chocs-cat/corral/commit/e4bfb1f0dea74edcb9532f339b22aafeb91175be)), refs [#276](https://github.com/chocs-cat/corral/issues/276)
* **cli:** install the plugin in Codex despite a slow listing or a marketplace that is gone ([#260](https://github.com/chocs-cat/corral/issues/260)) ([73b04d3](https://github.com/chocs-cat/corral/commit/73b04d31e283390918df8f410e5f0350fa2773d8)), refs [#134](https://github.com/chocs-cat/corral/issues/134) [#230](https://github.com/chocs-cat/corral/issues/230)
* **cli:** label a workspace on a symlinked project's path with the link's name ([#264](https://github.com/chocs-cat/corral/issues/264)) ([d93e870](https://github.com/chocs-cat/corral/commit/d93e8708a5b7f570e0101499a07c421dd6c6a3d1)), refs [#79](https://github.com/chocs-cat/corral/issues/79)
* close worktrees' workspaces before their main one, and say what keeps it open ([#282](https://github.com/chocs-cat/corral/issues/282)) ([556ba29](https://github.com/chocs-cat/corral/commit/556ba29c560c8651d10b9798629253894d84afff)), refs [#279](https://github.com/chocs-cat/corral/issues/279)
* **config:** keep comments, unknown keys, permissions and line endings when saving ([#251](https://github.com/chocs-cat/corral/issues/251)) ([f6c6857](https://github.com/chocs-cat/corral/commit/f6c6857279d72d1509e1407d65d6d84165e6269c)), refs [#88](https://github.com/chocs-cat/corral/issues/88) [#132](https://github.com/chocs-cat/corral/issues/132) [#182](https://github.com/chocs-cat/corral/issues/182) [#183](https://github.com/chocs-cat/corral/issues/183)
* **config:** keep split [[models]] in place and add no empty pane command when saving ([#267](https://github.com/chocs-cat/corral/issues/267)) ([04e4b9f](https://github.com/chocs-cat/corral/commit/04e4b9faadd28e2bab7b44507732f1c0a221b378)), refs [#252](https://github.com/chocs-cat/corral/issues/252)
* install from Homebrew without building every dependency from source ([#285](https://github.com/chocs-cat/corral/issues/285)) ([c2c2c4f](https://github.com/chocs-cat/corral/commit/c2c2c4fd5c28e6a760c62c1107f2de4fb2710e49)), refs [#194](https://github.com/chocs-cat/corral/issues/194)
* match herdr 0.9.5's agent kinds, and stop saying it refuses a leading slash ([#281](https://github.com/chocs-cat/corral/issues/281)) ([e812eea](https://github.com/chocs-cat/corral/commit/e812eeab2901ba5897ae78aa73e2a9020428f2aa)), refs [#7](https://github.com/chocs-cat/corral/issues/7)
* record an install by its command, survive an unknown ~user, and print commands fish can run ([#261](https://github.com/chocs-cat/corral/issues/261)) ([f575772](https://github.com/chocs-cat/corral/commit/f57577218438c9b6c649db1654f48dca5ad48fe7)), refs [#186](https://github.com/chocs-cat/corral/issues/186) [#234](https://github.com/chocs-cat/corral/issues/234) [#235](https://github.com/chocs-cat/corral/issues/235)
* run a pane command that is a shell alias or function, and say when one can't be parsed ([#265](https://github.com/chocs-cat/corral/issues/265)) ([8739bff](https://github.com/chocs-cat/corral/commit/8739bff10350d540115f9e4a09e75a74555004bb)), refs [#93](https://github.com/chocs-cat/corral/issues/93) [#95](https://github.com/chocs-cat/corral/issues/95)
* start an orchestrator given a long or multi-line goal by handing it over in a file ([#268](https://github.com/chocs-cat/corral/issues/268)) ([d40adf9](https://github.com/chocs-cat/corral/commit/d40adf93935dfe98b5344850b3fc8fe7c3e5c542)), refs [#200](https://github.com/chocs-cat/corral/issues/200)
* tell a refused herdr socket from a server that is down ([#269](https://github.com/chocs-cat/corral/issues/269)) ([954f5b8](https://github.com/chocs-cat/corral/commit/954f5b8c57491ca5ccac01c920fb780fb1df4214))
* **tui:** ask again before closing the others when an agent has started since ([#272](https://github.com/chocs-cat/corral/issues/272)) ([9f6e757](https://github.com/chocs-cat/corral/commit/9f6e757877f0ae0acbbf236f40f78696bad89959)), refs [#151](https://github.com/chocs-cat/corral/issues/151)
* **tui:** move a favorite among those the filter shows ([#271](https://github.com/chocs-cat/corral/issues/271)) ([76726ed](https://github.com/chocs-cat/corral/commit/76726edca7a8556656c08eb77d4376494eb6d7bd)), refs [#107](https://github.com/chocs-cat/corral/issues/107)
* **tui:** open projects on a double click, fold on the marker, and answer only the left button ([#256](https://github.com/chocs-cat/corral/issues/256)) ([c079bf5](https://github.com/chocs-cat/corral/commit/c079bf5edba7a06dd2fae475f30afb2a61c3357f)), refs [#170](https://github.com/chocs-cat/corral/issues/170) [#173](https://github.com/chocs-cat/corral/issues/173) [#190](https://github.com/chocs-cat/corral/issues/190)
* **tui:** open settings on out-of-range numbers, save only real edits, ask to discard once ([#254](https://github.com/chocs-cat/corral/issues/254)) ([7a5286e](https://github.com/chocs-cat/corral/commit/7a5286e41be04fcf569e9e5a86a1642810301b5d)), refs [#181](https://github.com/chocs-cat/corral/issues/181) [#184](https://github.com/chocs-cat/corral/issues/184) [#191](https://github.com/chocs-cat/corral/issues/191)
* **tui:** quit from any screen, keep keys typed after /, and pick only with the left button ([#258](https://github.com/chocs-cat/corral/issues/258)) ([5a84e03](https://github.com/chocs-cat/corral/commit/5a84e030cc12a864cbd9a114c4114f3228529d4b)), refs [#174](https://github.com/chocs-cat/corral/issues/174) [#250](https://github.com/chocs-cat/corral/issues/250) [#255](https://github.com/chocs-cat/corral/issues/255) [#257](https://github.com/chocs-cat/corral/issues/257)
* **tui:** scroll the details, step back with Escape, and ignore other mouse buttons in Settings ([#270](https://github.com/chocs-cat/corral/issues/270)) ([d49b3ef](https://github.com/chocs-cat/corral/commit/d49b3ef09394c34dc6c4e3a8f53ecc18a2e99bb8))

## [0.20.0](https://github.com/chocs-cat/corral/compare/v0.19.2...v0.20.0) (2026-12-24)


### Features

* **plugin:** give every agent in an orchestrator's run one shared rules file ([#243](https://github.com/chocs-cat/corral/issues/243)) ([49f9126](https://github.com/chocs-cat/corral/commit/49f912605f81cad1a39590fb95b6d9540a62d00e))

## [0.19.2](https://github.com/chocs-cat/corral/compare/v0.19.1...v0.19.2) (2026-12-24)


### Bug Fixes

* don't list a linked git worktree as a project of its own ([#241](https://github.com/chocs-cat/corral/issues/241)) ([36b9766](https://github.com/chocs-cat/corral/commit/36b9766816338fb66549961f7c51ea02a3792036))

## [0.19.1](https://github.com/chocs-cat/corral/compare/v0.19.0...v0.19.1) (2026-12-24)


### Bug Fixes

* **tui:** don't crash when an open project's directory is moved or deleted ([#239](https://github.com/chocs-cat/corral/issues/239)) ([c07dfd1](https://github.com/chocs-cat/corral/commit/c07dfd13a5b3300d1feb5aa37d249d10785921f5)), refs [#238](https://github.com/chocs-cat/corral/issues/238)

## [0.19.0](https://github.com/chocs-cat/corral/compare/v0.18.0...v0.19.0) (2026-12-23)


### ⚠ BREAKING CHANGES

* **plugin:** `corral plugin --json` no longer has `ref` and `pinned`, and gains `folder`; `local` is now also true for the plugin corral installs itself, from `folder`. The repo can't be added as a plugin marketplace any more; use `corral plugin install`.

### Features

* **cli:** corral upgrade installs corral's newest release ([#233](https://github.com/chocs-cat/corral/issues/233)) ([03da95c](https://github.com/chocs-cat/corral/commit/03da95c30d34dd9d4b8509d2661f0c319b3832fa))
* corral notices its new releases, and the TUI upgrades and restarts itself ([#236](https://github.com/chocs-cat/corral/issues/236)) ([3ecc376](https://github.com/chocs-cat/corral/commit/3ecc376b1e5258e7505c491edcb96dabbe03a114)), refs [#224](https://github.com/chocs-cat/corral/issues/224)
* **plugin:** install the agent plugin corral ships instead of the GitHub one ([#229](https://github.com/chocs-cat/corral/issues/229)) ([ee94014](https://github.com/chocs-cat/corral/commit/ee94014e97beb56eba8e37a89934ab2fcc744a9e)), refs [#223](https://github.com/chocs-cat/corral/issues/223) [#142](https://github.com/chocs-cat/corral/issues/142) [#218](https://github.com/chocs-cat/corral/issues/218) [#128](https://github.com/chocs-cat/corral/issues/128) [#141](https://github.com/chocs-cat/corral/issues/141)

## [0.18.0](https://github.com/chocs-cat/corral/compare/v0.17.2...v0.18.0) (2026-12-23)


### Features

* connect and disconnect herdr with corral herdr install and remove ([#215](https://github.com/chocs-cat/corral/issues/215)) ([0da09a2](https://github.com/chocs-cat/corral/commit/0da09a2a43979f80603bccd4ee6fd2e955ea0ef5)), refs [#201](https://github.com/chocs-cat/corral/issues/201)
* offer to connect herdr, from the TUI, the terminal and settings ([#217](https://github.com/chocs-cat/corral/issues/217)) ([64be07c](https://github.com/chocs-cat/corral/commit/64be07c65a1263db7e921f540e24457b48a158bc)), refs [#201](https://github.com/chocs-cat/corral/issues/201)
* record an orchestrator's crew, and show and finish it with corral crew ([#206](https://github.com/chocs-cat/corral/issues/206)) ([0b19a47](https://github.com/chocs-cat/corral/commit/0b19a479f97b60150f0f8f6a806662b3bdba60c8))
* show an orchestrator's crew in herdr's agents list ([#211](https://github.com/chocs-cat/corral/issues/211)) ([d639caa](https://github.com/chocs-cat/corral/commit/d639caa07245a8fd62ff03c140b05c32892af88a)), refs [#210](https://github.com/chocs-cat/corral/issues/210) [#201](https://github.com/chocs-cat/corral/issues/201)
* show crews in herdr's spaces list, tab bar and toasts ([#213](https://github.com/chocs-cat/corral/issues/213)) ([5b177e9](https://github.com/chocs-cat/corral/commit/5b177e95d2c1bcb6b07fd99ad5dfabca656fdd44)), refs [#201](https://github.com/chocs-cat/corral/issues/201)
* the orchestrator skill keeps its crew's record and closes finished agents ([#209](https://github.com/chocs-cat/corral/issues/209)) ([e129264](https://github.com/chocs-cat/corral/commit/e129264e1c75cca3f63ba1b4ba6091af9510efb1)), refs [#201](https://github.com/chocs-cat/corral/issues/201)


### Bug Fixes

* **cli:** say what to do with a [ui] table that has no tab_bar_right ([#221](https://github.com/chocs-cat/corral/issues/221)) ([d08ca91](https://github.com/chocs-cat/corral/commit/d08ca919c61f7bd1aa2569cfdba866fc95e38925))
* show the goal of a run still going, and check crews in herdr from end to end ([#219](https://github.com/chocs-cat/corral/issues/219)) ([361f643](https://github.com/chocs-cat/corral/commit/361f643c8075d683c06417b8ddb77e5c4c70d6ff))

## [0.17.2](https://github.com/chocs-cat/corral/compare/v0.17.1...v0.17.2) (2026-12-22)


### Bug Fixes

* count a utility pane whose command fails to launch as a failure ([#196](https://github.com/chocs-cat/corral/issues/196)) ([1f2d10e](https://github.com/chocs-cat/corral/commit/1f2d10e1e501476580436bd85d1dc25a6744a4aa))

## [0.17.1](https://github.com/chocs-cat/corral/compare/v0.17.0...v0.17.1) (2026-12-22)


### Bug Fixes

* fail cleanly on an unknown ~user in a path ([#185](https://github.com/chocs-cat/corral/issues/185)) ([1a5e285](https://github.com/chocs-cat/corral/commit/1a5e2852798d0d84bcc56bfea32a92d1c8e69f07))
* **tui:** answer dialogs with the mouse and fit them on 80x24 ([#175](https://github.com/chocs-cat/corral/issues/175)) ([9defcc2](https://github.com/chocs-cat/corral/commit/9defcc27194b731a76ab24f844043114d7039c3f))
* **tui:** end the log in "failed" when part of an operation failed ([#167](https://github.com/chocs-cat/corral/issues/167)) ([f8f03ef](https://github.com/chocs-cat/corral/commit/f8f03ef6fa61001e1e5952c868d83ebc717a8b9c))
* **tui:** keep a favorites change on screen when a rescan is running ([#169](https://github.com/chocs-cat/corral/issues/169)) ([35ccb0c](https://github.com/chocs-cat/corral/commit/35ccb0c098c848cee70835ef676ec3296ae9bcd5))
* **tui:** keep close questions in view, off other dialogs and to the left mouse button ([#189](https://github.com/chocs-cat/corral/issues/189)) ([631013d](https://github.com/chocs-cat/corral/commit/631013d1b49e5a5cb2a1b1d5884b1cb235b50fb7)), refs [#177](https://github.com/chocs-cat/corral/issues/177) [#178](https://github.com/chocs-cat/corral/issues/178)
* **tui:** keep config file changes made while the settings screen was open ([#180](https://github.com/chocs-cat/corral/issues/180)) ([fbd5582](https://github.com/chocs-cat/corral/commit/fbd5582a7ef158f2b0f766ae9472ad703e50e9d2)), refs [#101](https://github.com/chocs-cat/corral/issues/101)
* **tui:** make the settings root check follow the edited prune list ([#179](https://github.com/chocs-cat/corral/issues/179)) ([2f747e2](https://github.com/chocs-cat/corral/commit/2f747e29b676c8b56e2ec53ddd239507d3ffecff)), refs [#43](https://github.com/chocs-cat/corral/issues/43)
* **tui:** make the settings screen's lists, labels and folder picker respond as they look ([#187](https://github.com/chocs-cat/corral/issues/187)) ([0e561b6](https://github.com/chocs-cat/corral/commit/0e561b60e41aa9ec9f7619d8aef7139166ee43dc))
* **tui:** show the filter's own keys, and don't call harnesses missing before the first check ([#188](https://github.com/chocs-cat/corral/issues/188)) ([e7b0794](https://github.com/chocs-cat/corral/commit/e7b0794916bc57ddfa5173992bd33803140b87da))

## [0.17.0](https://github.com/chocs-cat/corral/compare/v0.16.0...v0.17.0) (2026-12-22)


### Features

* name an orchestrator's tab with a configurable string ([#160](https://github.com/chocs-cat/corral/issues/160)) ([5cfed56](https://github.com/chocs-cat/corral/commit/5cfed5627da906305e59c39390182d2885454e3b)), refs [#155](https://github.com/chocs-cat/corral/issues/155)
* **tui:** send a favorite command to a new agent session ([#162](https://github.com/chocs-cat/corral/issues/162)) ([05824bd](https://github.com/chocs-cat/corral/commit/05824bd1b530f0b05fb954622be5c1f140959386)), refs [#156](https://github.com/chocs-cat/corral/issues/156) [#94](https://github.com/chocs-cat/corral/issues/94)
* **tui:** shorten the keys bar and list every key in a ? panel ([#159](https://github.com/chocs-cat/corral/issues/159)) ([34761da](https://github.com/chocs-cat/corral/commit/34761da5b971c2bd5eb5f924a71e0425a10267b5))


### Bug Fixes

* **cli:** name the agents stop --all leaves running ([#164](https://github.com/chocs-cat/corral/issues/164)) ([8e2f22a](https://github.com/chocs-cat/corral/commit/8e2f22a342b6b8e067f2a2e18c994f0d4b460383))
* **tui:** draw project names in the normal text colour ([#157](https://github.com/chocs-cat/corral/issues/157)) ([cd6598d](https://github.com/chocs-cat/corral/commit/cd6598dcb44929d83c94dd6b248696aff6a85229))
* **tui:** open the agent when its workspace appears mid-build ([#165](https://github.com/chocs-cat/corral/issues/165)) ([1ad88a6](https://github.com/chocs-cat/corral/commit/1ad88a6670e5cfa27f4c80d811e854197aa63056))

## [0.16.0](https://github.com/chocs-cat/corral/compare/v0.15.1...v0.16.0) (2026-12-21)


### Features

* **tui:** close every other workspace from Control Center ([#148](https://github.com/chocs-cat/corral/issues/148)) ([0a2b7c9](https://github.com/chocs-cat/corral/commit/0a2b7c9916ef513d2dae266d8a4a35f060e04a71)), refs [#146](https://github.com/chocs-cat/corral/issues/146)

## [0.15.1](https://github.com/chocs-cat/corral/compare/v0.15.0...v0.15.1) (2026-12-21)


### Bug Fixes

* **cli:** update the agent plugin in Claude Code after an upgrade ([#140](https://github.com/chocs-cat/corral/issues/140)) ([c8d8918](https://github.com/chocs-cat/corral/commit/c8d89182293b0626b0e320241659f57265c3550c)), refs [#139](https://github.com/chocs-cat/corral/issues/139)

## [0.15.0](https://github.com/chocs-cat/corral/compare/v0.14.0...v0.15.0) (2026-12-21)


### Features

* attended and unattended modes for the orchestrator skill ([#137](https://github.com/chocs-cat/corral/issues/137)) ([78cb8dc](https://github.com/chocs-cat/corral/commit/78cb8dce4f27bdc7c5978d4eb5ae00e79c088507)), refs [#136](https://github.com/chocs-cat/corral/issues/136)

## [0.14.0](https://github.com/chocs-cat/corral/compare/v0.13.2...v0.14.0) (2026-12-20)


### Features

* **cli:** --prompt on corral tab and corral up ([#120](https://github.com/chocs-cat/corral/issues/120)) ([b00cda8](https://github.com/chocs-cat/corral/commit/b00cda879d048bbcb79bae779d2dec2d41b97ebe))
* **cli:** corral plugin and corral plugin install ([#127](https://github.com/chocs-cat/corral/issues/127)) ([729c65f](https://github.com/chocs-cat/corral/commit/729c65fcd69b6afde6d9ec4343c8f0d91edb37c8)), refs [#126](https://github.com/chocs-cat/corral/issues/126) [#118](https://github.com/chocs-cat/corral/issues/118)
* offer corral's plugin to Claude Code and Codex, with an off switch ([#131](https://github.com/chocs-cat/corral/issues/131)) ([d4beca9](https://github.com/chocs-cat/corral/commit/d4beca95b88171df1efb9871424fe95f6ec77377)), refs [#118](https://github.com/chocs-cat/corral/issues/118)
* the corral plugin for Codex too, with the orchestrator skill ([#125](https://github.com/chocs-cat/corral/issues/125)) ([fbe1f3e](https://github.com/chocs-cat/corral/commit/fbe1f3ee5af6b83b55bebbacdc53a863e9a9c397)), refs [#123](https://github.com/chocs-cat/corral/issues/123) [#121](https://github.com/chocs-cat/corral/issues/121)


### Bug Fixes

* **tui:** stop the settings screen's harness check when the screen closes ([#133](https://github.com/chocs-cat/corral/issues/133)) ([fe39dec](https://github.com/chocs-cat/corral/commit/fe39decceb9e4f5dbf0b70fc145b11ef14f8030f))

## [0.13.2](https://github.com/chocs-cat/corral/compare/v0.13.1...v0.13.2) (2026-12-18)


### Bug Fixes

* **tui:** don't refresh the footer once the app has no screen ([#112](https://github.com/chocs-cat/corral/issues/112)) ([7f8db2f](https://github.com/chocs-cat/corral/commit/7f8db2f15d979811b2e3cf9d3da8eba227174d68)), refs [#108](https://github.com/chocs-cat/corral/issues/108) [#104](https://github.com/chocs-cat/corral/issues/104)

## [0.13.1](https://github.com/chocs-cat/corral/compare/v0.13.0...v0.13.1) (2026-12-18)


### Bug Fixes

* **tui:** show the keys that move a favorite in the footer on a favorite ([#109](https://github.com/chocs-cat/corral/issues/109)) ([b3f82b6](https://github.com/chocs-cat/corral/commit/b3f82b6c47eb54161cab1f46f097502d66cbe97b)), refs [#105](https://github.com/chocs-cat/corral/issues/105)

## [0.13.0](https://github.com/chocs-cat/corral/compare/v0.12.0...v0.13.0) (2026-12-18)


### Features

* favorite projects in the config and the CLI ([#100](https://github.com/chocs-cat/corral/issues/100)) ([dd5298a](https://github.com/chocs-cat/corral/commit/dd5298adbaedd600cc35a6e62f334d760a1e588b))
* **tui:** favorites section with keys to mark and reorder them ([#103](https://github.com/chocs-cat/corral/issues/103)) ([86e3ca2](https://github.com/chocs-cat/corral/commit/86e3ca2123745f3ee23770c7895d17a4dfbb11a5)), refs [#97](https://github.com/chocs-cat/corral/issues/97) [#101](https://github.com/chocs-cat/corral/issues/101)

## [0.12.0](https://github.com/chocs-cat/corral/compare/v0.11.0...v0.12.0) (2026-12-17)


### Features

* open configured tabs in Control Center with --fresh ([#87](https://github.com/chocs-cat/corral/issues/87)) ([b907e68](https://github.com/chocs-cat/corral/commit/b907e68b2cc8f940c1bccbfabc7d2d209d01c1ad)), refs [#86](https://github.com/chocs-cat/corral/issues/86)
* **tui:** edit Control Center's tabs in the settings screen ([#92](https://github.com/chocs-cat/corral/issues/92)) ([32f8aac](https://github.com/chocs-cat/corral/commit/32f8aac0e3053fc301a8b049f0db3ff21c6dc7bf)), refs [#84](https://github.com/chocs-cat/corral/issues/84) [#53](https://github.com/chocs-cat/corral/issues/53) [#89](https://github.com/chocs-cat/corral/issues/89)

## [0.11.0](https://github.com/chocs-cat/corral/compare/v0.10.1...v0.11.0) (2026-10-28)


### ⚠ BREAKING CHANGES

* **config:** `corral config show --json` prints `utility` as `{"enabled": …, "panes": [...]}`, with the shorthand expanded and `split`, `direction` and `percent` null on the first pane. The old `top`, `bottom_left`, `bottom_right`, `top_percent` and `bottom_left_percent` keys are no longer in it. Config files that use them keep working.

### Features

* **config:** the utility tab is a list of panes, and lazygit skips folders outside git ([#67](https://github.com/chocs-cat/corral/issues/67)) ([23e0ed9](https://github.com/chocs-cat/corral/commit/23e0ed98863f89c38dab6a76526854ef650dbc58))
* **tui:** the settings screen picks the utility tab's layout from presets ([33f4b45](https://github.com/chocs-cat/corral/commit/33f4b45ab707877dc139706da00c7ea51c37a166)), closes [#21](https://github.com/chocs-cat/corral/issues/21)


### Bug Fixes

* **config:** saving keeps dotted utility and harnesses keys out of the tables it adds ([#74](https://github.com/chocs-cat/corral/issues/74)) ([20250e5](https://github.com/chocs-cat/corral/commit/20250e59486b2b64e067757855d3db8d2b5ba408)), closes [#72](https://github.com/chocs-cat/corral/issues/72)
* **config:** saving no longer breaks a config that writes [utility], panes or [[models]] as inline tables ([33f4b45](https://github.com/chocs-cat/corral/commit/33f4b45ab707877dc139706da00c7ea51c37a166)), closes [#68](https://github.com/chocs-cat/corral/issues/68)

## [0.10.1](https://github.com/chocs-cat/corral/compare/v0.10.0...v0.10.1) (2026-10-25)


### Bug Fixes

* **herdr:** corral --fresh starts a stopped herdr server ([#63](https://github.com/chocs-cat/corral/issues/63)) ([560eb35](https://github.com/chocs-cat/corral/commit/560eb35389c39cb49a3f7011dd185840ac19f038)), closes [#62](https://github.com/chocs-cat/corral/issues/62)

## [0.10.0](https://github.com/chocs-cat/corral/compare/v0.9.0...v0.10.0) (2026-10-23)


### Features

* **cli:** corral --fresh starts herdr over with one Control Center workspace ([#60](https://github.com/chocs-cat/corral/issues/60)) ([07160b5](https://github.com/chocs-cat/corral/commit/07160b5786747d10feedaae121f59e0926be1cf1)), closes [#56](https://github.com/chocs-cat/corral/issues/56) [#59](https://github.com/chocs-cat/corral/issues/59)

## [0.9.0](https://github.com/chocs-cat/corral/compare/v0.8.0...v0.9.0) (2026-10-19)


### Features

* corral reveal opens a folder in the file manager ([#49](https://github.com/chocs-cat/corral/issues/49)) ([307a606](https://github.com/chocs-cat/corral/commit/307a6066c212bbb574094ca0be19a4ff5f41c4e0))
* **tui:** r reveals the selected project's folder ([#52](https://github.com/chocs-cat/corral/issues/52)) ([032f017](https://github.com/chocs-cat/corral/commit/032f0172b4cd7194c4f80e4aeb8306daefd3ab48))

## [0.8.0](https://github.com/chocs-cat/corral/compare/v0.7.0...v0.8.0) (2026-10-15)


### Features

* list nested folders that aren't git repos (opt-in) ([#41](https://github.com/chocs-cat/corral/issues/41)) ([6169b75](https://github.com/chocs-cat/corral/commit/6169b75521c14bffd581ac0e72e47e929a97e06b)), closes [#39](https://github.com/chocs-cat/corral/issues/39)

## [0.7.0](https://github.com/chocs-cat/corral/compare/v0.6.0...v0.7.0) (2026-10-09)


### Features

* **harnesses:** upgrade Claude Code and Codex ([#33](https://github.com/chocs-cat/corral/issues/33)) ([a3bdb9d](https://github.com/chocs-cat/corral/commit/a3bdb9d27d69867cc27cd7f870577e0887dee048))

## [0.6.0](https://github.com/chocs-cat/corral/compare/v0.5.1...v0.6.0) (2026-10-08)


### ⚠ BREAKING CHANGES

* **config:** [[models]] no longer replaces the default list, the [efforts] table is no longer read, and the generic "codex" model is gone.

### Features

* **config:** built-in models from Claude Code and Codex, kept apart from custom ones ([#31](https://github.com/chocs-cat/corral/issues/31)) ([7ec5b1b](https://github.com/chocs-cat/corral/commit/7ec5b1b74ffc2c7d436ba83e88e1fb6ad727b372))

## [0.5.1](https://github.com/chocs-cat/corral/compare/v0.5.0...v0.5.1) (2026-09-27)


### Bug Fixes

* point project URLs and the Homebrew tap at chocs-cat ([#25](https://github.com/chocs-cat/corral/issues/25)) ([7108a68](https://github.com/chocs-cat/corral/commit/7108a6865fb3d74722d34b9e76480d299adb2de8))

## [0.5.0](https://github.com/johnfoland/corral/compare/v0.4.0...v0.5.0) (2026-09-27)


### Features

* size the utility tab's panes and install yazi/lazygit from corral ([#22](https://github.com/johnfoland/corral/issues/22)) ([3f7fd7b](https://github.com/johnfoland/corral/commit/3f7fd7b3435c646c10bcaec97a4bdc22e6979e0f))

## [0.4.0](https://github.com/johnfoland/corral/compare/v0.3.0...v0.4.0) (2026-09-26)


### ⚠ BREAKING CHANGES

* `corral up --fill` and `--force-fill` are gone, and up's JSON result drops the `closed` and `kept_running` fields.

### Features

* remove fill and force-fill ([#17](https://github.com/johnfoland/corral/issues/17)) ([a756a99](https://github.com/johnfoland/corral/commit/a756a99f3395d03386b86bd9ac32ae82be7d21e0))


### Bug Fixes

* **tui:** keep the header one line on click; separate the root with • ([#18](https://github.com/johnfoland/corral/issues/18)) ([d5df227](https://github.com/johnfoland/corral/commit/d5df227829b28ec6d53683c05b21bbbb71aa0708))

## [0.3.0](https://github.com/johnfoland/corral/compare/v0.2.0...v0.3.0) (2026-09-26)


### Features

* list the home directory as a project, first, labelled ~ ([#15](https://github.com/johnfoland/corral/issues/15)) ([68764a0](https://github.com/johnfoland/corral/commit/68764a06b3cdab1aa7f260b0e94934d0415d5092))

## [0.2.0](https://github.com/johnfoland/corral/compare/v0.1.1...v0.2.0) (2026-09-25)


### Features

* **tui:** settings screen for every config option ([b312330](https://github.com/johnfoland/corral/commit/b312330ed462a24fdb7876c1c0ad61becf665abb))


### Bug Fixes

* **tui:** keep the project list's keys from acting behind dialogs ([a9e9dfa](https://github.com/johnfoland/corral/commit/a9e9dfa56fbc6f0c4baf06a6c28a006375b123e1))

## [0.1.1](https://github.com/johnfoland/corral/compare/v0.1.0...v0.1.1) (2026-09-25)


### Documentation

* install from Homebrew as johnfoland/tap/corral-herdr ([e14e8fd](https://github.com/johnfoland/corral/commit/e14e8fd4b79aa9749d52dffff176f1e10114b4e9))

## 0.1.0 (2026-09-25)


### Features

* initial corral release ([cbb4ff1](https://github.com/johnfoland/corral/commit/cbb4ff1dc0e5a169d9c999cd857f77f6ef71d155))


### Bug Fixes

* publish to PyPI as corral-herdr ([a6d4cab](https://github.com/johnfoland/corral/commit/a6d4cab405cfacb0444d105bd405a32ae2f9c42c))
* **tui:** don't crash when a refresh outlives the widgets ([8311947](https://github.com/johnfoland/corral/commit/8311947be4076687ce5b554c0aacfcd81c73aa1f))
