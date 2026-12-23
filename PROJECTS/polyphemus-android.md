# polyphemus-android: working knowledge

The Android app: reads the CGM, runs forecasting on device, owns the patient's
data, pushes to paired BLE peripherals over the link, and can mirror a
subset outward or send encrypted photo features to an analysis server (see
*Outbound destinations*).

Kotlin + Compose, multi-module Gradle, with a Rust core (`crates/polyphemus-core`) over
JNI. MIT. Sideload-only, never a store listing. Android 12+ on arm64-v8a and
x86_64; tested on one phone.

> Some of this project's knowledge is **deliberately not here**: device protocol
> work, the branch seam, and safety-override design stay in the project's own
> memory and its own repository, because this repository is public. See
> `../skills/common-boundary`. Absence from this file is not absence of rules:
> read the project's own skills.

## Priorities

Performance > easy-to-refactor > easy-to-understand, stated by the author. Code
quality is held high because the repository is public.

**All heavy compute runs off the main thread.** Inference, dose grid-search,
statistics recomputation, backups and database writes go to background
dispatchers, WorkManager, or the foreground service. The UI observes reactively
and must never block.

## Target device

**Floor: Android 12 / API 31. ABIs: arm64-v8a and x86_64**, one list,
`polyphemus.abis` in `gradle.properties`, read by the cargo-ndk cross-build and every
`abiFilters`. Release lint runs with `NewApi` fatal and `checkDependencies`, so an
unguarded call above API 31 in any module, JVM modules included, fails the build.
Below API 33 and on x86_64 nothing has run on hardware; that path has run on an
x86_64 API 31 emulator, which has no Bluetooth.

The test phone: **Redmi K90 Max** (`ro.product.model 2604FRK1EC`, adb codename
`prague`), **MediaTek Dimensity 9500 / MT6993**, NPU **APU 990**, Android **16** /
SDK **36**, HyperOS OS3.0, arm64-v8a, ~16 GB RAM, 165 Hz panel. Step counter
present.

The NPU stack is **NeuroPilot / Neuron**, not NNAPI (deprecated on Android 16),
but nothing reaches it. The APU sits idle; see *Inference runtime*. Do not
describe this phone's accelerated path as an NPU one.

Runtime page size is **4 KB**, not 16 KB. The NDK build targets 16 KB ELF
alignment anyway, and a 16 KB-aligned `.so` loads correctly on a 4 KB-page kernel:
alignment at or above page size is always safe. Forward-compatible, not a bug;
do not "fix" it.

## Inference runtime

**ExecuTorch**, one exported model on **one** backend: **CPU fp32 via XNNPACK**,
which the stock `executorch-android` AAR registers. No integer quantization. The
seam that keeps the backend replaceable is still there, but `InferenceFactory`
registers this one and `BackendId` carries no other executing path.

**Only an `executorch_xnnpack` artifact loads.** `ModelStore` refuses a descriptor
declaring any other engine, so a model built for a delegate this runtime does not
register never loads. No model ships in the APK. A zoo or T1DMAI model is downloaded on
demand from the Hugging Face collection `0xdeadf1sh/blood-glucose-forecasters` (Models →
BG Forecasting); the list is fetched only on Sync and cached. General mode can sync and
download, but lists, selects and runs no model. Any other model arrives by zip import or by
`adb push` of its `.pte` and `descriptor.json` into the app's external-files
`models/` directory.

**Only a horizon-tied fan grown by the head's own table decodes.** `parse_descriptor`
refuses a descriptor without `constants.SPREAD_TIE_BETA` or with any
`constants.SPREAD_GROWTH` but `"learned-step-table"`, and a head block whose
`decoder` is not `"learned-step-weights"` (`../SPEC/inference.md` §8.1–8.2).
`HeadModel::parse` refuses a head file whose `spread_growth` is missing, not
`(P·S, 6)`, or holds a non-finite or non-positive entry. The fan is decoded by
`HeadModel::decode`, so it is grown by the table of the head it came from; a model
with no usable head file decodes no fan. The adapter fit's backward holds the
`g·(1 + β·|delta|)` scale constant, as training does.

**Only `risk-v8` loads, with the lookahead its descriptor names.** `parse_descriptor`
refuses a descriptor without `geometry.LOOKAHEAD_PATCHES`, one whose
`MAX_CONTEXT_PATCHES` is not `T − P − L`, and a head block whose `step_weight` is not
`(P·S, P+L+1)` (`../SPEC/inference.md` §4, §8.2). `build_graph_input` takes announced
doses over all `P + L` patches and refuses any other length; a calculator roll
advances by `P` and announces the next `L` patches' doses too.

**There is no GPU or NPU inference.** The NeuroPilot runtime ships through Play
feature delivery, which a sideload-only build cannot fetch, and the stock
ExecuTorch AAR registers the XNNPACK CPU delegate and nothing else.

Everything numerically sensitive (the Savitzky-Golay causal smoother,
normalize/denormalize, the Kovatchev transform and its inverse, quantile assembly)
runs in the **fp32/fp64 Rust core on CPU**. Only the transformer core runs in
the ExecuTorch graph.

The artifact is a **single fixed shape**; the graph is cut in risk space, with the
anchor, inverse transform and quantile assembly left to Rust. The exporter is
in `polyphemus-ai/exporters/`, and the **descriptor is the sole source** of pre/post
constants: the app never parses a checkpoint pickle, and parses the descriptor
in the shape the exporter writes rather than projecting it onto a second schema.
`../SPEC/invariants.md` §4 says why those constants come from the descriptor.

**The model input carries no exercise.** `crates/polyphemus-core/src/preproc.rs` takes
either layout of `../SPEC/inference.md` §6–7 from the descriptor's `inputs` block
and refuses any other channel list or feature count. The app keeps its exercise
record and its panels, and none of it reaches a forecast.

**An events model reads logged rows.** `curve.rs` `point_dose` turns a stored
row into its onset descriptors and `event_channels` lays them on the grid, pinned
by `testdata/pipeline_golden_events.json` to the converter that built the
training corpus. That fixture, `pipeline_golden.json` and both reference descriptors
come from `polyphemus-ai`'s exporters run on **untrained** `risk-v8` weights: they pin
the arithmetic, and their fans mean nothing. The basal schedule produces no event. A blind model
(`masked_channel_policy: blind`) is given no announced dose: the dose advisor
refuses, the sensitivity probe withholds, and an adapter fit has no
counterfactual and so no verdict.

**A context patch with no measured reading is masked as a gap.** The series
assembly names each such patch, and `build_graph_input` masks it under
`../SPEC/inference.md` §7.3 rather than reading the carried-forward value. An
interpolated slot is not a reading. Nothing in the app holds a geometry of its
own: sequence length and context bounds come from the descriptor, and the graph
input is built in the Rust core.

**The head is re-runnable, and that is the adapter seam.** The graph emits
`hidden`, the trunk's state for every patch, and the export ships the head's
weights, `step_weight` last, beside the artifact. The head maps the last
`PREDICTION_PATCHES + 1` rows of `hidden` through `step_weight`
(`../SPEC/inference.md` §8.2) and runs its MLP on the result, so it reproduces
`head_raw` outside the graph and can put a low-rank adapter on the step states.
The trunk stays frozen inside the `.pte`; a fit is a few thousand numbers trained
from the patient's own matured windows. A head that does not reproduce the
graph's own output is refused.

**One adapter per model, on the forecast.** It serves the live cycle, the dose
path and the backtest. A fit trains on forecast windows drawn from up to a year of
every sensor's measured readings; where two sensors overlap in time, the
authoritative one keeps the window. A window is admitted only if no meal or bolus
starts inside its horizon. Candidates sit on an hourly grid and, for each meal or
bolus, immediately beside it: the horizon opens on the step after it. Onsets 15
minutes apart or less count as one event; basal is not an event.

**An adapter is refused at attach unless it has been measured against the model's
own dose response.** A few thousand parameters fitted to one patient's weeks can
null the model's marginal response to insulin with a rank-1 map, score better on
the loss it was fitted on, and leave the dose calculator reading a forecaster
that does not move when insulin is added, which is what the predicted-low veto
tests, since that rail reads the median line and not a band edge. Two things
stand against it: a distillation term pinning the adapted response to the frozen
model's during the fit, and a verdict measured on held-out forecast windows and
stored on the adapter's row. The refusal is structural rather than a disabled
button, covers an adapter nobody measured as well as one that failed, and is
overridable only by a deliberate second action that sticks to that row.

Attaching or detaching an adapter keeps that model's band correction and stored
predictions. A channel-affecting edit or deletion of a logged meal or dose drops
both: those forecasts were conditioned on a history that no longer exists. The band correction goes only where the window it was fitted over
reaches the change; a blanket drop would narrow the displayed band over a
week-old correction, the wrong direction to fail in.

Dose advice is scored on the fp32 XNNPACK CPU path or not at all. A model served
by the `StubBackend` (no artifact, or one that would not load) publishes no
forecast: nothing is drawn, stored, pushed or alarmed on, and the Models note
names the missing `.pte`.

**Cold start**: the model needs a minimum context of patches before it may
predict, and a configurable warm-up window on top suppresses forecasts until
enough *measured* context has accrued.

**The band correction is fitted here, per patient.** No exported descriptor
carries a `conformal_delta`, so the fan the phone draws is the raw fan until the
user asks for a fit from the Models drill-down. That fit is
`../SPEC/inference.md` §8.4's, run in the Rust core over `(forecast, realized)`
windows at the model's own horizon, stored per model id. The windows are not the
stored forecasts: the fit replays the authoritative sensor's last fortnight through
the model as it runs now, by the backtest's rules, on every 16th origin, adding a
pass midway between until the calibration split reaches its floor. An attached
adapter replays as it runs live, and the result notes it may be in-sample. The
correction reaches three fans that are drawn and nothing that classifies:
the BG panel's forecast overlay, the hindsight sweep beside it, and the forecast
record pushed to link peripherals (`../SPEC/link.md` §5.5). All three, or a raw
fan would state a second and narrower uncertainty beside a calibrated one. The sweep
applies it in-sample to the rows the delta was fitted on, which §8.4's
exchangeability argument does not cover; this is accepted, because nothing the sweep
draws is read by anything. Every classifier (alarm
engine, calculator rails, accuracy suite) reads the raw fan, the `prediction`
table stores the raw fan, and the median never moves. A stored correction lapses one fitting
window after it was made. Each model refresh fingerprints an id's files; a
changed fingerprint drops that id's correction and stored forecasts and detaches
its adapters.

**Every model the app runs is an exported graph.** There is no on-device
forecaster without a descriptor and an artifact, so a device with no `.pte`
publishes no forecast, and neither does the warm-up window.

**One model runs: the selected one.** The Models list shows every installed model, and
its radio picks the one that is loaded and forecast each tick, transformer or zoo. An
unselected model loads only for an on-demand run (a backtest, Compare, an adapter fit)
and closes after it. No setting raises the count. A switch forecasts at once; until that run
lands, the model's last forecast shows if it is within the freshness limit and from the same
source.

**Two hours of any forecast are shown; the rest is drawn apart.** `DISPLAY_HORIZON_MS` in
`core/model` caps a longer model's forecast at 2 h for the glance, the predicted-excursion
alarms, the top-bar status, the link's forecast and outlook records, and the graph's
auto-follow edge. The graph draws the full horizon, the fan and median past 2 h in the
theme's `outline` colour, and reaches it by panning. The band correction is fitted and applied at the model's own
horizon, then cut.

**A backtest scores a model on days it did not forecast.** The Models drill-down
replays the last 30 or 90 days, or the whole record, through one model as it runs
now (offset, adapter, smoothing) on every sensor with readings, hidden ones
included: one forecast per measured slot, each built from that sensor's readings and what the phone had
logged by then: readings by `rxWallMs` (the sensor's own sample instant over the
connected session), meals and doses by `loggedAtMs`. An edit or deletion made
after the replayed instant shows in the replay. The replayed
forecasts are paired with their own sensor's realized BG by the stored forecasts'
rule and scored, pooled across sensors, by the same suite. Nothing is written to
`prediction`; nothing reaches the band fit, which runs its own replay,
the hindsight sweep, an alarm or a dose. An attached adapter scores in-sample on
the days it was fitted on.

**Zoo models are a second family, kept apart.** A `t1dm-zoo-1` bundle
(`../SPEC/zoo.md`) imports through the same zip path, or downloads in its Hugging
Face form: `HfCatalog` fetches every root descriptor, then exactly the `artifact` and
`head.file` each names, each checked against its LFS sha256 or git blob sha1, writes the
descriptors last, and records which model ids each repo installed. The same path
installs the collection's T1DMAI repos, whose models `ModelStore` then discovers like
any other. Removing a repo deletes those models; the repo stays listed. `ModelStore.discover`
skips it so the transformer path never sees it. `ZooController` parses every zoo
descriptor, loads the selected one alone, runs it each forecast tick from
`fitBgSeries` and `ChannelBuilder.rawDoseSlots`, and publishes its own predictions flow. A zoo model may be selected: `InferenceController.onZoo`
then puts its forecast first in `InferenceState.predictions` and persists it, so the
graph, glance, link and predicted-excursion alarms follow it. `authorityModelInfo`
stays null, so the dose advisor and the sensitivity probe withhold; no adapter or band
fit takes it. The bg window fill and the fan are in the Rust
core (`zoo.rs`), pinned to `polyphemus-ai`'s `zoo.golden` vectors.

**Compare** builds one backtest plan sized to the longest context of every installed
model, runs the models on it one after another, and scores each only on the origins
all of them forecast, so the ranking is on shared windows. The scores of the last
run are stored (`agent.scores`, on this phone only) for the agent. A model's scores are
dropped when its file, adapter or band offsets change, and all of them are void while
the low or high alarm or the BG filter differs from the run's.

**A descriptor without a `kovatchev` block is refused, not defaulted.** Its
physical bounds are what the rail-pinned degeneracy check tests against; given the
wrong range that check cannot fire.

**The BG pre-filter is the app's, not the contract's.** The reference pipeline
applies no smoother. The app offers a causal Savitzky-Golay filter on BG only,
before normalization: the degree-2 fit over `x[t−(w−1) : t+1]` read at `t`, left
edge replicated with `x[0]`. The window is odd, one of `1, 7, 13, 19, 25` samples,
default `7`; `w = 1` is the raw signal. For `w = 7` the taps are
`[5, −3, −6, −4, 3, 15, 32] / 42`. `last_bg` is read off the filtered series, so the
filter moves the anchor; wider windows cut white noise but settle slower on a turn
and overshoot a spike further. Carb and insulin are never filtered. BG clamping to
the descriptor's range and the zero floor on doses sit outside the filter. One
window is shared by the forecast cycle, the calculator's rolls and the dashboard
overlay; `build_context` rejects a non-odd window, so callers snap to a detent.

**The band fit's split and floors.** The replayed windows are ordered by origin
and split chronologically, older 70 % calibration, newer 30 % held out and scored,
so the stored coverage and width describe windows the correction never saw. Below
144 calibration windows the correction is zero and the panel states both counts;
the crate raises any lower threshold to 19, where the extreme levels' order
statistics would clamp. A model whose horizon cannot be read from its descriptor
is not fitted. While a rolled band is drawn, the BG panel's overlay and hindsight
sweep drop the correction: the roll's tail runs past the horizon the delta was
fitted at, and one panel carries one basis. A roll no longer than the validated
horizon, or a degenerate one, draws only a median and takes nothing away. The
descriptor's `conformal.enabled` flag is read by nothing.

**How an adapter is fitted.** Windows are replayed through the graph to recover
`hidden` (never stored: it goes stale with the artifact) and paired with the BG
that followed; a horizon gap drops the window, a context gap is masked as the cycle
masks it. A horizon may hold meals and boluses unless the fit switches them off. The
fit dialog sets the window count, spacing, context, held-out share, rank, scale,
epochs, learning rate, weight decay, distillation weight and sites. The loss is read on the assembled fan, under one of three objectives:
**RMSE** (median squared error through 120 min plus the other six levels' pinball
loss, each over its frozen training mean; a model shorter than 120 min is refused),
**DTS A** (the same with the DTS grid's `|risk|`), or **Dose response** (pinball
over the seven levels in risk space). The gradient is analytic, gated by a
finite-difference test. The newest share of windows is held out and scored each
epoch on the objective's metric; the best epoch is returned, the frozen head
included, with before and after stored on the adapter's row. Under Dose response
an epoch is returnable only if the counterfactual guard passes it, unless the guard
cannot pass the frozen head either.

**The counterfactual guard, in detail.** Each window is replayed again with one
unit of rapid insulin added to the horizon as the preset's action curve (an events
model takes it as one bolus at the horizon's first step, merged with any bolus
there). The distillation term pins the adapted median's difference to the frozen
model's, in risk space; its weight is the fit's *Insulin protection*, 0 disabling it.
The guard runs whatever that weight is. At attach the same response is measured on
up to 512 held-out windows: the ratio in risk space, the mg/dL-per-unit pair beside it gating the
"nothing to preserve" floor. The verdict is Pass, Blocked or Inconclusive, stored
with its inputs; `LabController.attach` refuses Blocked, Inconclusive and
unmeasured, which is what an imported or restored adapter is. A re-fit makes a new
row with no override. The guard measures preservation, not correctness: a
wrong-signed response passes if the adapter keeps the sign, and exposing that is
the sensitivity probe's job.

**An adapter fails closed.** A model whose attached adapter cannot be applied (an
unusable head, a graph with no `hidden`) publishes no forecast that cycle, rather
than a frozen one that would be stored and alarmed on unmarked. The head's
reproduction of `head_raw` is checked once per model at first run; a mismatch
disables the adapter path for that model. The adapted fan is the one forecaster:
drawn, stored, pushed, classified and rolled by the calculator. Adapters are in
the `lora` table and are included in the archive; a restore brings them back detached.

**Curve editing.** `Edit` on the BG panel selects a stretch by drag; **Cut** erases
every stored BG in it, the only deliberate destruction of measured data in the app,
and **Undo** restores the last cut with provenance for the session. A fit window's
anchor must be a measured reading: the pinball target, the frozen baseline and both
guard reads are taken against it.

## Safety posture

**Advisory only. The app never actuates insulin**: no pump, no closed loop. It
recommends; the patient administers. That is the mitigation that makes
model-driven calculators defensible at all.

The fail-closed architecture, essential and not to be weakened:

- a **model-free** threshold and loss-of-signal alarm path, independent of
  inference and with no dependency on the inference module
- a **forecast-degeneracy guard** in Rust: NaN, rail-pinned flat output,
  collapsed band, mis-ordered quantiles
- **every rail structurally fail-closed** on missing or degenerate input: it
  blocks rather than silently doing nothing. No rail judges the anchor reading's
  age; the decision card shows it
- a point-of-decision confirmation the user must acknowledge

Guard-rail *toggles* exist (bolus-IOB ceiling, predicted-low veto), but
their thresholds are user-set and deliberately **unbounded**: the author
explicitly overrode a proposed compiled ceiling. Advisory-only plus manual
administration is the safety net. Respect that decision.

Interpolated or warm-up readings never clear an alarm. A threshold alarm clears or
steps down only on a measured value past the crossed threshold by
`AlarmConfig.clearMarginMgdl`, and no older than the newest measured reading. A
restarted service seeds the engine from the last stored measured reading, so loss
of signal still fires when the sensor never returns.

No CI runs these on push; the gates are local. `:calc:testDebugUnitTest` pins the
calculator invariants, and `cargo test -p polyphemus-core` holds the core to bit-for-bit
vectors.

## Outbound destinations

Five, and none is a contract. Settings → Privacy lists them, each with its
switch; **Offline** (`privacy.offline`) stops the first four at once.

- **The Nightscout bridge** is one way, and sends only BG, carbohydrate and bolus, to a
  host speaking the Nightscout `/api/v1` subset. It sends whenever the user has
  configured a URL and a secret, left the switch on, and Offline is off. A plain
  `http://` URL is refused before a byte leaves unless the user opted that one
  host in (`ns.cleartext_host`); a refused row stays queued. **Remove** deletes
  the secret, the URL and every queued row at once.
  Not a specification: it binds nothing but `Polyphemus`, and nothing about it
  belongs in `SPEC/`.
- **OpenStreetMap tile servers.** The exercise review's map fetches basemap
  tiles directly while a bout is being read, when Map tiles
  (`privacy.map_tiles`) is on and Offline is off; otherwise it draws the track
  over cached tiles or a plain backdrop and requests nothing. Nothing of the
  patient's is sent, but the request discloses which tiles are being looked at,
  and a review of a recorded route is what that is a function of.
- **The analysis server** (repository `polyphemus-backend`, the app's private backend) is used only while Encrypted analysis (`privacy.analyze`,
  on by default) is on, Offline is off, and a server URL (`analyze.url`, empty
  by default) is set, in Settings → Polyphemus settings. **Analyze** on a capture
  in Twin → Captures sends it the CKKS-encrypted input vector of that photo
  (features, capture date, image type and the answers entered); setup sends the
  evaluation keys; model packs and encrypted results are fetched. The first-run
  intro, on its Privacy and Face scan steps, sends one request without the access
  code to learn whether the server answers, under the same three conditions; it
  offers the face scan only if it does, and otherwise shows what stands in the
  way. The photo, the
  secret key and decrypted results never leave the phone; captures and
  reports (a job record with its decrypted output, kept apart from the photo
  and read in Twin → Reports) are stored on it, each store encrypted under its
  own Keystore-wrapped key; with Keep reports (`analyze.keep_reports`, on by
  default) off a result is held in memory only; the server sees request times and sizes, the model addressed, the
  access code and the network address. A plain `http://` URL is refused unless
  that one host was opted in (`analyze.cleartext_host`). The bearer token is
  sent only to the origin its code was redeemed on. `polyphemus-android`'s
  `docs/ANALYZE.md` is the public summary; the wire contract and the pipeline
  details belong to `polyphemus-backend`, not to `SPEC/`.
- **Remote llama.cpp servers** are used only while Remote models (`privacy.agent_remote`,
  off by default) is on and Offline is off. The user adds servers in Models →
  Foundation; Connect, saving one and opening the workspace ask only for its
  model list and running context. **A question in the workspace, opened by
  tapping the eye, sends the selected server parts of the record in readable
  form**: what the user types, says or photographs, the model's notes, the app's predicted low if glucose is allowed, and whatever its
  tools return. Each server has a switch per data group, all on by default:
  photos, photo reports, GPS exercise routes and app settings included. A group
  added by a later version starts on for a stored server too. Keys, tokens, sensor
  names and serials, Bluetooth addresses and the names of linked devices are in no
  group. What was exchanged with one server, notes included, is never sent
  to another, nor to the same one after a group it relied on is switched off.
  After each reply the same conversation is sent to the same server once more to
  predict the next question, unless Predict my next question
  (`privacy.agent_guess`, on by default) is off.
  Turning Remote models off or Offline on ends a reply under way. A plain
  `http://` URL is refused unless that one host was opted in, and a redirect is
  not followed. The API key is Keystore-wrapped and is deleted when the URL
  moves to another origin.
- **Android system backup and device transfer** run only while System backup
  (`privacy.system_backup`, off by default) is on. `SystemBackupAgent` reads the
  switch from a mirror file in `noBackupFilesDir`, because a full backup runs
  without `PolyphemusApplication`. A cloud backup also needs the transport's
  client-side encryption flag while `privacy.system_backup_e2e` (on by default)
  is set; a phone-to-phone transfer is exempt from that second switch.
  Keystore-wrapped secrets and the external files are never copied. Offline does
  not gate it.

## The agent workspace

`:agent`, `:feature:workspace` and `app/agent/`. It binds nothing but `Polyphemus`:

- The model's SQL and Starlark run over a copy of the permitted tables in an
  isolated process (`:sandbox`, crate `polyphemus-sandbox`) with no file, network or
  database access and bounded time and memory.
- `RecordCopy` copies the record and `PanelCopy` what the other panels show. A
  sensor is named by its counter, a linked device by its place in the list, and
  settings pass the configuration export's allowlist. Signal rows carry glucose
  only while the glucose group is on.
- The record is copied anew for every question, and stays as it is while one is
  answered. Glucose and steps before yesterday are read again only when that
  stretch has changed (`RecordCopy`), and the sandbox is sent only rows it does not
  hold. Nothing of the copy is kept once the workspace is left.
- A question that follows a lookup tells the model that earlier results may be
  old. A note added or reworded meanwhile goes with the next question.
- The model writes nothing to the record. A meal or measurement is a form the
  user saves; insulin has no form.
- The bolus calculator runs under its own rails and its result is drawn on a card
  by the app. **The amount goes to the server**, with the warnings that name no
  other amount; a refusal's reason and a rescue's carbs stay on the card. The
  calculator's own screen does not show that run.
- `DoseGuard` cuts any sentence of the model's naming an insulin amount, with two
  exceptions: it speaks of the past and a lookup in the same turn returned an
  amount the record holds, or it repeats the newest calculation exactly, for the
  same carbs and not as a further dose. It matches wording in English, German,
  French and Turkish.
- A calculated dose may be repeated for five minutes and until insulin, a meal or
  exercise is logged (`Quote`); a later run that gives no dose voids it. The
  amount is then blanked in replies already shown. A saved reply never holds it.
  The server's copy of the conversation and the stats page keep it.
- A reply is shown as its steps in order (`Step`): what the model thought, said
  and called, with how long each took. Thoughts and times are stored with the
  workspace and never sent back to a server. `DoseGuard` filters a thought too,
  and cuts even a current calculation from it.
- `day_replay`, `estimate` and `compare_meals` are worked out by the app
  (`Reviews`), drawn by it and told to the model as finished figures. None names
  a dose to take. All three need diabetic mode and the glucose group;
  `estimate` and `compare_meals` also need meals and insulin.
- `day_replay` with a time runs the selected model at that instant on the readings
  and entries the phone held then. It shares the backtest's one-at-a-time slot.
- `estimate` gives drift on basal alone per quarter of the day, from hours at
  least 4 h after a meal, bolus or exercise and 2 h after a low, and sensitivity
  from corrections that stood alone for 4 h. Each needs three days or corrections.
  The sensitivity probe's figure is shown beside the record's.
- `rank_models` orders the forecast models for a goal by the stored Compare
  scores. For lows and highs the highest recall wins among models with a precision
  of at least 0.5 and at least 20 such readings to judge by. The order is a
  default: the model sees every score and may choose another model, or several.
- `forecast` takes up to three named models. They run through the preview path
  and are told beside the model in use. No choice of the agent's changes the
  selected model, an alarm or the dose calculator.
- `photo_models` asks the analysis server for its models, their scores and the
  analyses left. The tools are fixed in the app; the server's answer is text and
  never defines a tool. They are offered only with encrypted analysis set up.
- `analyze_photo` runs a stored photo through the encrypted analysis. It shows a
  card that waits for a tap, unless Analyze without asking
  (`AgentPrefs.autoAnalyze`, off by default) is on; then it starts at most two
  per question. A photo with a report is not sent again, and keys are never made
  or uploaded by it. **The decrypted result goes to the llama.cpp server in
  readable form**, so both tools need the photos and photo reports groups.
- A server with a context of 32768 tokens or more is given longer tool results.
- The eye opens the workspace only with a model chosen, Remote models on and
  Offline off; otherwise a dialog names what is missing.
- A low is shown by the header alone; the model is told of it with the question.
- In general mode the agent has no glucose, insulin, basal, statistics, forecast
  model or sensor table, no tool that needs one, and no setting that names a
  threshold (`DataGroup.DIABETIC`). The prompt names the mode. Switching to
  general mode ends what the model may see of the conversation so far, and it no
  longer reads notes it took in diabetic mode.
- The model may rename the workspace. It is told when the name is one the app
  made up, and is never sent the name itself.
- `self_check` gives the model its own state: model, speed, context, limits,
  sampling, tools and mode. It can change none of it. The server's name, which
  the user typed, is left out.
- A line starting with a slash is a command (`Command`) and is never sent as it
  stands. `/compact`, `/retry` and `/report` reach the server; the others run on
  the phone, and the server sees neither them nor their cards. A note given with
  `/note` goes with a later question like any other.
- `/compact` sends the conversation to the same server once more for a summary,
  which then replaces it in the context. The screen keeps the original, and an
  edit further up brings the messages back. The summary holds no dose.
- Editing a question deletes everything after it except saved replies.
- A copied reply has its calculated doses blanked and is marked sensitive on the
  clipboard.
- Settings → Agent switches tools off by group and sets the limits a new
  workspace starts with; `agent.prefs` is not exported.
- Workspaces are stored in `noBackupFilesDir` under their own Keystore-wrapped
  key and go with *Erase all data*.
- The model's notes can be read, reworded and deleted from the workspace menu. A
  conversation that was already given a note keeps it.
- A chart, diagram or report is Vega-Lite, Mermaid or Markdown written by the
  model; the app runs its queries and fills in the data. `DrawEngine` draws it in
  a hidden web view with no network, files or bridge to the app, evaluates
  expressions with Vega's interpreter instead of `eval`, and shows the result as
  markup with scripts off. Every web view handles the death of its renderer,
  which would otherwise end the app and the monitor with it.
- A drawing whose text names an insulin amount is refused, and a column named
  for insulin must be read from the `insulin`, `basal_schedule` or `on_board` table.
- A drawing leaves the phone only through Android's print dialog, opened by the
  user.
- The libraries are not in the repository: `:feature:workspace:drawLibraries`
  downloads them from npm, pinned by SHA-512, and keeps them in the Gradle home.

## The measurement store

Manual health logs (weight, blood pressure, pulse, sleep, temperature, SpO₂,
ketone, labs, caffeine, alcohol) and the camera's pulse and respiration are in
one `measurement` table. It binds nothing but `Polyphemus`:

- `MeasurementType` in `core/model` is the only definition of each type's key,
  storage unit, display conversions and input range. Nothing else may restate one.
- `tsMs` is the instant of the measurement and is **not** on the five-minute
  grid; `SPEC/invariants.md` §1 governs the `sample`, meal and dose series, not
  this table. `tzOffsetMin` follows §2.
- Record and display only: no reference range, judgement label or advice, and no
  path into dosing, alarms or inference.
- Local only: never bridged to Nightscout or the link. It leaves the phone only
  in a file the user picks: the CSV/JSON export and the health report PDF, both
  user-started. The backup archive carries it, merged on each row's `clientId`; a delete writes an
  `event_tombstone` of kind `measurement` that a restore honours.

Medications sit beside it in `medication` and `medication_intake`: a list and a
taken-or-skipped log, under the same limits and the same archive discipline
(tombstone kinds `medication` and `medication_intake`). No screen lists, logs or
edits either table, or the measurements; the rows are read by Stats, the export,
the health report PDF and the backup archive. `MedicationReminders` runs with
`enabled = { false }`: it posts nothing, and each sync (process start, `TIME_SET`,
`TIMEZONE_CHANGED`) cancels any alarm, notification and snooze an earlier build armed.

A logged meal and a food may also carry protein, fat and energy. They are a
record only: carbohydrate and GI stay the sole meal inputs to the appearance
curve, the calculators, the forecast and the Nightscout bridge, and
`MealMacrosChannelTest` and `NightscoutMappersTest` pin that.

Trackers (`Settings → Trackers`) switch each of these on or off for display; a
tracker switched off keeps its rows. Every manual tracker is off until switched
on, and medications are on until switched off; only explicit switches are stored
(`health.tracker_choices`).
The camera's pulse and respiration chart on Stats → Vitals whatever the
switches say. Steps are recorded only while Record steps
(`privacy.record_steps`) is on; off is the same state as a denied
`ACTIVITY_RECOGNITION` grant.

MediaPipe's `tasks-core` bundles Google's datatransport, which would upload usage
statistics on every face scan. The manifest removes its backend discovery service
and both schedulers, so each event is dropped unsent, and
`TelemetryManifestTest` pins the removal. A MediaPipe upgrade can bring it back:
re-check the merged manifest.

The bridge uses the durable outbox: one FIFO queue, drained each pass up to a
request budget, every row age- and size-evictable. A host that is off,
unreachable, or rejecting its secret backs its rows off. Offline alone stands the
queue down: no pass runs, so nothing is sent, backed off or evicted. A BG row is due the moment it is written; a treatment waits out the
withdrawal window an undo recalls it inside. A backlog is metered rather than
burst: a third party is owed no flood, and the budget is what meters it.

Basal and exercise are withheld deliberately. Nightscout's basal is a **rate**
where §3 makes ours an **amount**, and `exercise` is carbohydrate-equivalent
disposal whose sign is opposite a meal's. Either mapping misreports the record
while looking plausible. Relabelling does not rescue basal either: the host's IOB
sums every treatment carrying an `insulin` field and never reads `eventType`, so
a day's long-acting lands there as one rapid bolus.

Nothing bridged carries a bare grid timestamp. A BG entry carries the reading's
unsnapped `measuredAtMs`, the sensor's own sample clock over the connected
session. A treatment carries its grid slot plus the sub-slot
milliseconds of the instant it was logged (`loggedAtMs`, or `updatedAt` on a row
without one), so an edit that moves the event moves it on the host. The host keys
by timestamp and discards a collision with a `200`, and the grid manufactures
collisions: it puts a meal and the bolus taken with it on one instant, and two
readings contesting one slot on one `date`. Do not "restore" the grid here; the
grid still governs the phone's own record. Only measured readings are bridged:
gap-fills and warm-up values stay on the phone.

The `/api/v1` write has no idempotency key, so a lost acknowledgement can
duplicate an upload. The phone narrows that window by reading back before a
retry; it does not close it. What comes back is not what was sent: the observed
host rewrites `notes` and `enteredBy`, normalises `created_at` to UTC,
materialises absent amounts as `0`, and ignores `find[…]` queries outright.
Recognition tolerates all of that and is pinned by tests carrying verbatim
response bodies. Treat any new assumption about what a host preserves as false
until a real response says otherwise.

## Platform traps: HyperOS / MIUI

**Background BLE scanning stops when the screen locks.** This is not a process kill (the
foreground service survives and its heartbeat keeps advancing): the platform
*suspends* a backgrounded app's scan. `dumpsys bluetooth_manager` is decisive:
the scan reads `Filter Suspended` rather than `Filter`. Scan *mode* is a red
herring; a suspended scan delivers nothing at any mode, and `onScanFailed` never
fires because suspension is not a failure. The diagnostic discriminator is a
process that is alive while the newest reading timestamp is frozen.

Two mitigations, both costly: **offloaded batch scanning** while locked (the
controller buffers in hardware and the OS flushes on roughly a five-minute timer)
at the price of latency and dropped marginal signal; or holding a
genuinely-interactive display behind a dimmed activity, which is heavy on
battery. A plain background `startActivity` is **BAL-blocked on Android 16**; the
working raise is a full-screen-intent notification.

**Foreground-service type matters.** `dataSync` carries a cumulative daily
runtime cap and cannot be started from `BOOT_COMPLETED` on Android 15+, which
kills an always-on service. `connectedDevice` has neither limit.

**Thermal sensors are unreadable.** A sideloaded app cannot read any absolute
CPU/SoC/GPU/NPU temperature: sysfs thermal zones are denied even via `run-as`,
and `HardwarePropertiesManager` requires device-owner. Never ship a sysfs thermal
path. What works: `getThermalHeadroom(forecastSec)` (1.0 marks the severe-throttle
point and follows the slow skin sensor, so treat it as a sustained-load gate
rather than a per-inference thermometer), `getThermalHeadroomThresholds()`, the
coarse thermal-status bucket, and battery temperature.

**Notification icons.** The prominent icon HyperOS shows in the shade is the
static `<application android:icon>`, immutable at runtime. `setSmallIcon` drives
only the status-bar silhouette; `setLargeIcon` renders but lands on the *right*,
leaving two mismatched icons. Theming the notification app-chip is not achievable
here.

**Lock-screen notifications** are hidden by default: MIUI classifies any silent
notification as suppressible and removes the AOSP control. One device-wide secure
setting restores them; it persists across reboot and cannot be set by an app on
the user's behalf.

**Install quirks.** Session-split installs fail with
`INSTALL_FAILED_USER_RESTRICTED`; use `adb install -r`. A *new package* install
also needs a physical tap unless "Install via USB" is enabled.
`POST_NOTIFICATIONS` prompts even after `install -g`; grant it before a scripted
launch or the dialog stalls the launch.

## Platform traps: Android 12 and other phone makers

**Below API 33 the GATT stack calls only the value-less callbacks**, with the
bytes on the shared characteristic. A callback that overrides only the
value-carrying `onCharacteristicChanged`/`onCharacteristicRead` receives nothing
on 31–32, silently. Every transport extends `core:ble`'s `GattCallbackCompat`
(both generations reach `onNotify`/`onRead`) and writes through
`writeCharacteristicCompat`/`writeDescriptorCompat`. The debug AiDEX probes are
`@RequiresApi(33)`.

**A random-address handle needs API 33** (`getRemoteLeDevice`). Below it
`remoteLeDeviceCompat` returns null for a random address, so a CT5 is found by
scan rather than redialled at its stored address; a public AiDEX address still
dials.

**Exact alarms.** `USE_EXACT_ALARM` exists from 33; 31–32 hold
`SCHEDULE_EXACT_ALARM`, pre-granted and revocable. A revoked grant schedules the
alert repeat inexactly rather than not at all.

**A background foreground-service start is refused from 31** unless the app is
exempt from battery optimization. The CGM watchdog's restart depends on it; the
app asks for the exemption once per install.

**Phone makers add their own kill switches** (autostart, sleeping apps, app
launch), whose state no app can read. Settings › Background opens the maker's
page by component name and falls back to the app's details page, since the
components move between OS releases. Only the Xiaomi component is confirmed to
exist, on the test phone.

**uniffi's bindings reference `java.lang.ref.Cleaner`** (API 33). They probe for
it by reflection and fall back to JNA's cleaner, so `core/native/lint.xml`
ignores `NewApi` in the generated sources only.

## Build traps

- **`cargo test -p <libs>` skips the root binary.** A non-exhaustive match in a
  binary crate passes the test gate and fails `cargo build --release`. Always
  build the release profile in any Rust gate. Related: `cmd | tail` returns
  *tail's* status and masks a cargo failure; capture `PIPESTATUS[0]`.
- **Room rejects leftover columns.** Room compares the live table to the entity
  exactly on open and crashes on launch on any difference, so a column removed
  from an entity must also leave the table: `ALTER TABLE … DROP COLUMN` on the
  bundled SQLite driver, not a leave-the-column migration. Verify a migration both
  by instrumented test *and* by a real reinstall over old data: they catch
  different failures.
- **Stale cross-compiled `.so`.** If the Rust sources are not declared as task
  inputs, Gradle repackages an old library while the bindings reference new
  functions. The signature is an `UnsatisfiedLinkError` naming
  `uniffi_..._checksum_func_*`.
- **`cargo` and `cargo-ndk` must be on `PATH`** or the build fails.
  `cargo install`ed tools are in `~/.cargo/bin`, not on the default path here.
- **No NDK found skips the native build silently**, and the APK packages whatever
  `.so` an earlier build left in `build/generated/jniLibs`. The NDK is looked up
  under `ANDROID_NDK_HOME`, `ANDROID_NDK_ROOT`, then the first SDK path set
  (`ANDROID_HOME`, `ANDROID_SDK_ROOT`, `local.properties`), so an SDK without
  `ndk/` skips even when a later path has one.
- **Lint runs inside the Gradle JVM** (`android.experimental.runLintInProcess`).
  Release lint covers every module; a separate lint JVM beside the Gradle one
  exceeds a 4 GB build cap and is OOM-killed.
- **Wrapping arithmetic in checksums.** A checksum that summed in wider precision
  than the specification passed every published golden vector (none of which
  overflowed) while failing on real data, where the fail-closed gate then dropped
  every frame silently. Test against real captures, not only golden vectors.

## Driving the device over adb

**Do not type text into the app with `adb shell input text`.** It has a known IME
race that drops or rotates the first character, with `localhost` arriving as
`ocalhostl`.

**When the phone cannot reach the laptop over the network** (access-point
isolation on public WiFi is the usual cause), pipe the connection down the USB
cable:

```sh
adb reverse tcp:<port> tcp:<port>    # then point the app at 127.0.0.1:<port>
```

The mapping persists until the device disconnects or the adb server restarts;
`adb reverse --list` confirms it.

## Debugging discipline

When something that **used to work** breaks, it is a regression: something
changed. Do not chase the symptom by disabling protections: optimization tiers,
full-mode shrinking, keep-everything rules, lint, or safety gates. Ask what
changed since it last worked, and inspect the resolved dependency graph for
transitive version bumps before touching build flags. A version pin that restores
the known-good state beats switching off an optimization the author wants on.

## Link

Optional; the app is fully functional without it. `../SPEC/link.md` is the
contract. The phone is the central and holds any number of pairings, one link
each; no ESP32 peripheral is built, and `polyphemus-kde` is the peripheral in use.

The session crypto and every frame and record codec are the Rust crate
`crates/polyphemus-link`, which `polyphemus-kde` builds from this checkout by path;
`crates/polyphemus-core/src/link.rs` is only its uniffi face, and `:link` reaches it
through the `LinkCodec` port. The GATT UUIDs in `LinkGatt` are the one second
copy, pinned to the crate's `records_golden.json` by `LinkGattGoldenTest`.

ERR_EPOCH, ERR_AUTH and a STATUS epoch mismatch never touch keys: the link shows
the pairing refused and retries at the backoff ceiling. A rotation handshakes on a
separate session and keeps the live keys until the peripheral confirms.

Pairing runs from the Security panel, or on debug builds from the `LINK_*`
broadcasts (`docs/LINK_BLE.md`). A reconnect tries the cached address first, a direct
connect that needs no scan; the scan by name, which the screen-lock suspension
above stops, is the fallback. A live link reads RSSI and STATUS every 15 s; a
failed STATUS read tears the link down and reconnects it (`../SPEC/link.md` §7). Pairings made before multi-device support named no
device and are dropped on first start: re-pair.

## Working with the author on this project

- The phone is a daily driver. It may be disconnected between tasks, never
  mid-task. Say plainly when it is about to be needed.
- Each phase runs as its own multi-agent workflow, by standing preference.
- Never commit a Nightscout URL or secret, a sensor serial, personal thresholds, or
  planning notes. Those belong in gitignored local configuration.
