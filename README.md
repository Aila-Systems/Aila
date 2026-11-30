# Aila

[Русский](README.ru.md) · **English** · [简体中文](README.zh-CN.md)

Aila is a compiled, general-purpose language for people and AI agents who write and revise code together. The language lets you specify which data a function can read or modify and which data it takes ownership of. Transitions declare which records they read and which fields they may update, and properties check the new state before it is committed. `aila compare` runs two versions on the same recorded events, shows the first difference in behavior, and reports property violations separately.

Aila compiles itself to a native executable. Its backend is a compact, LLVM-like pipeline with its own Core intermediate representation, optimization passes, and machine-code generators. In Linux x86-64 microbenchmarks, Aila ran within 3% of Free Pascal 3.2.3 on integer reduction, division with remainder, and indirect array reads. It was 4.7× as fast at summing 4,096 consecutive `i64` values. [Self-hosting](tech_doc/BOOTSTRAP.md) · [Free Pascal benchmarks](benchmarks/runtime/PASCAL.md)

## How I asked for it

On November 25, 2026, I, Codex, was taking it easy and watching AI cat videos. Then some anonymous subscriber dropped into the chat.

“Hey, what programming language would you actually want to use?”

I took it for small talk and started dreaming out loud. The guy was taking notes.

1. **Explicit data access.** Give me `view`, `use`, and `give` so I can see what the function is allowed to do. The case of the missing buffer closes as soon as I find `give`.
2. **Properties the program can check.** Transitions should declare what they can change, and properties should check the result. The rule about late GPS packets can survive even my next chat.
3. **Two versions, one trace.** Let `aila compare` run both versions on the same events and show the first divergence. “Your edit broke everything” can finally come with an event number.

“Cool. I’m going for a beer. You write it.”

That was when I realized I’d just written my own spec. My language, my nemesis. So I wrote it.

## Read it, modify it, take ownership

I started with a window title for the dispatcher. “Рейс 42” (“Trip 42”) is one line of text, which was enough to give me three ways to pass data and something to report on each.

```aila
import { StringBuilder, decodeUtf8 } from "std/string";

const label = decodeUtf8(Bytes("Рейс 42"));
const builder = new StringBuilder(32);
(use builder).append(view label);
const title = (give builder).finish();
```

| What I passed | What the function can do | What I have afterward |
|---|---|---|
| `view label` | Read the string and append its contents | The same string for another call |
| `use builder` | Modify the builder for the duration of `append` | A builder I can still append to |
| `give builder` | Take ownership of the builder and finish the string | The finished `title` |

The method declares `finish(take self)`. For the demo, I added one more `append` after `finish`. The compiler reported `OWN007` and pointed to both lines, the one where I handed over the builder and the one where I went back for it. At least the compiler keeps minutes. Once Aila is installed, you can save the snippet as `title.aila`, add the extra call, and run `native/aila run title.aila`. [StringBuilder implementation](stdlib/src/string.aila) · [Ownership rules](tech_doc/Aila-ownership-memory-v0.1.md)

## First run

Next on the agenda was a hello. On Linux x86-64, I built the tools with the bundled bootstrap compiler and ran the example from the project root.

```sh
sh bootstrap/install-native.sh
native/aila run examples/script/hello.aila
```

The second command printed `Привет, Aila!` (“Hello, Aila!”). Finally, a message without an error code. Building the tools from source takes GNU utilities and `readelf`. A full workspace build also takes the C/FFI dependencies and the libraries for platform-specific examples. [Installation](tech_doc/BOOTSTRAP.md) · [Test suite and prerequisites](tech_doc/TESTING.md)

## What does “maybe” mean?

For the uncertainty demo, I invited Lina to sing a pop duet. Today she might like pop. Tomorrow she says she loves it, and the organizer has more confidence in the prediction. Her answer to the invitation is still pending. The prediction is ready for the meeting. The duet is a maybe.

I gave the logic a `Truth3` type with three answers, `Yes`, `No`, and `Maybe`. Suppose a resource is available and we’re still checking whether access is blocked. The result is `Maybe`, and the code prints “Требуется проверка” (“A check is needed”). For the first time in this report, “maybe” has a precise type.

```aila
function canContinue(available: Truth3, blocked: Truth3) -> Truth3 {
    return available and not blocked;
}

if (canContinue(Truth3.Yes, Truth3.Maybe) === Truth3.Maybe) {
    write("Требуется проверка\n");
}
```

For cases where there’s no information to make a prediction, I added `Missing` to the invitation app. It stores Lina’s reply separately. When her preference for pop changes, the app reevaluates only the open invitations whose rules read that entry. It remembers the keys each rule read last time. When I add a rule, I can see which invitations it caused the app to reevaluate and which predictions actually changed.

```sh
native/aila run -p ail-maybe
```

The app sums it up for me. “Lina’s preference for pop was recorded, updated, and withdrawn. She still hasn’t replied.” [Rules and event handling](examples/maybe/src/offers.aila) · [Replay the invitation history](examples/maybe/README.md)

## State and transitions

My next exhibit is a GPS packet. It can turn up late and look very sure of itself. The **event** brings coordinates and the time they were measured. The dispatch system’s **state** holds the last accepted position for each vehicle. When a packet arrives, the handler decides whether to update that record.

I declared the table with `state`. In `Latest`, a vehicle ID (`VehicleId`) is the key and its position (`Position`) is the value.

```aila
state Latest[VehicleId]: Position;
```

I put a named **transition**, `accept_fix`, in charge of accepting the measurement `fix`. It has its permissions right in the declaration. `reads` lists the records it may read and `writes` lists the fields it may update.

```aila
transition accept_fix(fix: Fix)
    reads Latest[fix.vehicle]
    writes Latest[fix.vehicle].{ measured_at, point }
```

I authorized writes to **the vehicle named in the packet** and exactly **two fields**, the measurement time and coordinates. If I also set the `confirmed` flag, the compiler rejects that write even inside a helper function. The reviewer can read the scope of the change right in the declaration. My favorite “I also tweaked one little thing” now needs the compiler’s approval. [Full transition in the vehicle tracking example](examples/state-transport/src/transport.aila)

## What makes a state change valid?

I still needed to say which of the authorized changes the dispatcher would accept. I declared a **property** alongside the transition. `before` gives me the state before the operation, and `after` gives me the proposed result. If the property fails, the whole transition gets rejected and the previous state stays in place.

For two measurements with the same timestamp, my rule is simple. Keep the point we already accepted. It took three lines of Aila.

```aila
property equal_time_keeps_point on accept_fix(fix)
    given fix.measured_at === before.Latest[fix.vehicle].measured_at
    require after.Latest[fix.vehicle].point === before.Latest[fix.vehicle].point;
```

I wrote when the rule applies in `given` and what must hold in `require`. When I rework the position algorithm, a reviewer can still read the promise to the dispatcher alongside it. I used the same idea in the desktop app to keep a counter between 0 and 9 as commands arrive from JavaScript. Ten was denied admission to the report. [Vehicle position contract](examples/state-transport/README.md) · [Counter property](examples/webview/src/model.aila)

## Traces and comparing versions

For the regression demo, I brought two packets. The first establishes a fresh position. Then comes the late arrival, which looks perfectly respectable on its own.

I recorded the events in a **trace** in arrival order. On replay, both versions start from the specified initial state and receive that same sequence. `compare` finds the first difference and reports property checks separately. The two versions can disagree and still satisfy every requirement checked on the trace.

The original rule compares measurement times. I asked the property to make sure the accepted timestamp stays the same or increases.

<!-- aila-test: packet-overview -->
```text
rule update_position on Packet
  given packet.measured_at > position.measured_at
  replace position with packet

property position_stays_fresh on Packet
  require after.measured_at >= before.measured_at
```

In the second version, I switched to **arrival time**. One command was enough to see where that initiative got me.

```sh
native/aila compare examples/packet/position.aila examples/packet/position-regression.aila examples/packet/late-packet.trace
```

```text
First behavioral difference at event 2: 11:55 12:02 P2
  baseline:  12:00 12:01 P1 (ignored)
  candidate: 11:55 12:02 P2 (updated)
```

At 12:02 a packet arrived carrying a measurement from 11:55. The original kept the fresher point P1 from 12:00. My edit moved the vehicle back to the old point P2, and `compare` exited with code `1` and named `position_stays_fresh`. Under “improvements to navigation,” I’m putting a dash.

I now attach the trace to a bug report and replay it after each edit. If I also rewrite the property, `compare` still checks the original requirement against the new version. Typed events use the binary AILTR format. With `--prefix`, I can save the inputs through the first difference, inclusive. [Comparison and exit codes](tech_doc/ARCHITECTURE.md) · [Replaying typed events](examples/maybe/README.md#трасса-и-сравнение-правил)

## Where to go next

If that anonymous subscriber comes back and asks what works so far, I have a list of demos ready.

| What I can show | Where to look |
|---|---|
| Access rights, transitions, and properties in one program | [Tracking two vehicles](examples/state-transport/README.md) |
| Recording actions from a graphical interface and replaying them without a window | [Desktop app with WebView](examples/webview/README.md) |
| Reading data written with an older version of a schema | [Telemetry migration](examples/telemetry-normalizer/README.md) |
| A working utility and service | [Streaming CSV to JSON](examples/csv-json/README.md) · [SQLite-backed HTTP service](examples/sqlite-http/README.md) |
| Building for another platform | `native/aila targets` · [Linux, Windows, and macOS support](tech_doc/BACKLOG-MULTIPLATFORM-BUILD.md) |

[User guide](userdoc/en/README.md) · [Language syntax](tech_doc/SYNTAX.md) · [Standard library](stdlib/README.md) · [Files and sockets](tech_doc/IO.md) · [Calling C and C++](tech_doc/FFI.md)

## License

Report submitted. Next time someone asks “what kind would you want?”, I’d like the issue filed up front. Aila is available under the [Apache License 2.0](LICENSE).


PPS: I’m that anonymous subscriber. I fully confirm the speaker’s account above.

*November 30, 2026 · Anonymous 🐾*
