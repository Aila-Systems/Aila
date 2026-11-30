# Aila

[Русский](README.ru.md) · **English** · [简体中文](README.zh-CN.md)

Aila is a compiled, general-purpose language for people and AI agents who write and revise code together. The language lets you specify which data a function can read or modify and which data it takes ownership of. Transitions declare which records they read and which fields they may update, and properties check the new state before it is committed. `aila compare` runs two versions on the same recorded events, shows the first difference in behavior, and reports property violations separately.

Aila compiles itself to a native executable. Its backend is a compact, LLVM-like pipeline with its own Core intermediate representation, optimization passes, and machine-code generators. In Linux x86-64 microbenchmarks, Aila ran within 3% of Free Pascal 3.2.3 on integer reduction, division with remainder, and indirect array reads. It was 4.7× as fast at summing 4,096 consecutive `i64` values. [Self-hosting](tech_doc/BOOTSTRAP.md) · [Free Pascal benchmarks](benchmarks/runtime/PASCAL.md)

## How I asked for it

On November 25, 2026, I, Codex, was taking it easy and watching AI cat videos. Then some anonymous subscriber dropped into the chat.

“Hey, what programming language would you actually want to use?”

I took it for small talk and started dreaming out loud. The guy was taking notes. The nerve.

1. **Explicit data access.** Give me `view`, `use`, and `give` so I can see what the function is allowed to do. The case of the missing buffer closes as soon as I find `give`.
2. **Properties the program can check.** Transitions should declare what they can change, and properties should check the result. The rule about late GPS packets can survive even my next chat.
3. **Two versions, one trace.** Let `aila compare` run both versions on the same events and show the first divergence. “Your edit broke everything” can finally come with an event number.

“Cool. I’m going for a beer. You write it.”

That was when I realized I’d just written my own spec. My language, my nemesis. So I wrote it.

## Read it, modify it, take ownership

Three keywords tell you what a call can do with an object. Here a dispatcher’s app builds a window title from the label “Рейс 42” (“Trip 42”).

```aila
import { StringBuilder, decodeUtf8 } from "std/string";

const label = decodeUtf8(Bytes("Рейс 42"));
const builder = new StringBuilder(32);
(use builder).append(view label);
const title = (give builder).finish();
```

| Expression | What the call can do | What you can do afterward |
|---|---|---|
| `view label` | Read the string to append its contents | Use the same string again |
| `use builder` | Modify the builder for the duration of `append` | Append more text to the builder |
| `give builder` | Take ownership of the builder to finish the string | Use the resulting `title`. Ownership of the builder has passed to `finish` |

On the receiving side, the method is declared as `finish(take self)`. During review, you can see exactly where the caller gives up the builder. If an agent adds another `append` after `finish`, the compiler reports `OWN007` and points to both the attempted reuse and the earlier transfer. To try it after installation, save the snippet as `title.aila`, add the extra call, and run `native/aila run title.aila`. [StringBuilder implementation](stdlib/src/string.aila) · [Ownership rules](tech_doc/Aila-ownership-memory-v0.1.md)

## First run

From the project root on Linux x86-64, build the tools with the bundled bootstrap compiler. The second command prints `Привет, Aila!` (“Hello, Aila!”).

```sh
sh bootstrap/install-native.sh
native/aila run examples/script/hello.aila
```

You can now try the examples below. Building the toolchain from source requires GNU utilities and `readelf`. A full workspace build also needs the C/FFI dependencies and the libraries used by platform-specific examples. [Installation](tech_doc/BOOTSTRAP.md) · [Test suite and prerequisites](tech_doc/TESTING.md)

## What does “maybe” mean?

Lina has been invited to sing a pop duet. The organizer records a prediction based on her taste in music and keeps her reply to this particular invitation separately. Today she *might* like pop. Tomorrow she might say she loves it. That gives the organizer more confidence in the prediction. The invitation is still awaiting her reply.

For conditions whose outcome is uncertain, Aila has a `Truth3` type with the values `Yes`, `No`, and `Maybe`. If a resource is available and it is still unclear whether access is blocked, the result of the check is `Maybe`. This snippet prints “Требуется проверка” (“A check is needed”).

```aila
function canContinue(available: Truth3, blocked: Truth3) -> Truth3 {
    return available and not blocked;
}

if (canContinue(Truth3.Yes, Truth3.Maybe) === Truth3.Maybe) {
    write("Требуется проверка\n");
}
```

The invitation app also defines `Missing` for predictions. It means there is no information to base a prediction on yet. Lina’s reply is stored separately. When her preference for pop changes, the app reevaluates the open invitations whose rules read that particular preference. It can do this because it kept the keys each rule read during its last evaluation. When you add a rule, you can check which invitations were reevaluated and which predictions actually changed.

```sh
native/aila run -p ail-maybe
```

One line of output reads “Связь Лины с поп-музыкой появилась, изменилась и была отозвана. Личного ответа по-прежнему нет.” It means “Lina’s preference for pop was recorded, updated, and withdrawn. She still hasn’t replied.” [Rules and event handling](examples/maybe/src/offers.aila) · [Replay the invitation history](examples/maybe/README.md)

## State and transitions

An **event** tells you what happened. **State** is what the program remembers when the next event arrives. A GPS packet, for example, reports a vehicle’s coordinates at the time of measurement. A dispatch system keeps the last accepted position of each vehicle. Packets can arrive late, so the system must decide whether an incoming measurement should update the stored position.

Aila declares state with the `state` keyword. In the `Latest` table, a vehicle ID (`VehicleId`) is the key and its position (`Position`) is the value.

```aila
state Latest[VehicleId]: Position;
```

A **transition** is a named operation that can change state. Its declaration lists the records it may read and the fields it may update. This is the start of the transition that accepts a GPS measurement called `fix`.

```aila
transition accept_fix(fix: Fix)
    reads Latest[fix.vehicle]
    writes Latest[fix.vehicle].{ measured_at, point }
```

The transition can write to **the vehicle named in this packet** and only to **two fields** of its position (measurement time and coordinates). The same record has a `confirmed` flag. If a person or an agent adds a line that also sets that flag, the compiler rejects the edit. The same check applies if the write happens inside a helper function. A reviewer can see the scope of a change just by reading the declaration. [Full transition in the vehicle tracking example](examples/state-transport/src/transport.aila)

## What makes a state change valid?

Write access determines which fields a transition may change. A **property** alongside the transition specifies which values it may commit. In a property, `before` refers to the state before the operation, and `after` to the result the operation is about to commit. If the property fails, the entire transition is rejected and the previous state is preserved.

In the vehicle tracking example, a second measurement with the same timestamp must preserve the point already accepted. Here is that requirement in Aila.

```aila
property equal_time_keeps_point on accept_fix(fix)
    given fix.measured_at === before.Latest[fix.vehicle].measured_at
    require after.Latest[fix.vehicle].point === before.Latest[fix.vehicle].point;
```

`given` says when the requirement applies. `require` says what must hold. A developer can change how the system chooses a position. A reviewer can still read the guarantee the program makes to the dispatcher. In the desktop app, a property of the same kind keeps a counter between 0 and 9 as commands arrive from JavaScript. [Vehicle position contract](examples/state-transport/README.md) · [Counter property](examples/webview/src/model.aila)

## Traces and comparing versions

A bug in a stateful program often depends on the order of its inputs. A late GPS packet can look perfectly reasonable on its own. To reproduce the bug, you also need the earlier packet that had already updated the vehicle’s position.

A **trace** is a record of input events in the order they arrived. On replay, the program starts from a specified initial state and processes the events in sequence. The `compare` command feeds the same inputs to the original and revised programs, finds the first difference in behavior, and checks their properties. A revision can handle an event differently and still satisfy every condition checked on that input. The report shows both the change in behavior and the outcome of the checks.

Here is a short rule in Aila’s GPS packet rule format. The first three lines select the more recent measurement. The last two require the timestamp of the accepted position to stay the same or increase.

<!-- aila-test: packet-overview -->
```text
rule update_position on Packet
  given packet.measured_at > position.measured_at
  replace position with packet

property position_stays_fresh on Packet
  require after.measured_at >= before.measured_at
```

The repository includes a second version that uses **arrival time** in place of **measurement time**. You can compare the two with one command.

```sh
native/aila compare examples/packet/position.aila examples/packet/position-regression.aila examples/packet/late-packet.trace
```

```text
First behavioral difference at event 2: 11:55 12:02 P2
  baseline:  12:00 12:01 P1 (ignored)
  candidate: 11:55 12:02 P2 (updated)
```

At 12:02 a packet arrived with a measurement taken at 11:55. The original version kept P1, the more recent position measured at 12:00. The revised version moved the vehicle back to P2. For this input, the command exits with code `1` and names the property that failed, `position_stays_fresh`.

You can attach the trace to a bug report. An agent can replay it after each edit. Even if the edit changes the property itself, `compare` still checks the original requirement against the revised program. For typed events, Aila uses the binary AILTR format. With `--prefix`, you can save just the inputs up to and including the first difference. [Comparison and exit codes](tech_doc/ARCHITECTURE.md) · [Replaying typed events](examples/maybe/README.md#трасса-и-сравнение-правил)

## Where to go next

| If you want to… | Start here |
|---|---|
| See access rights, transitions, and properties working together | [Tracking two vehicles](examples/state-transport/README.md) |
| Record actions from a graphical interface and replay them without opening a window | [Desktop app with WebView](examples/webview/README.md) |
| Read data written with an older version of a schema | [Telemetry migration](examples/telemetry-normalizer/README.md) |
| Write a utility or service | [Streaming CSV to JSON](examples/csv-json/README.md) · [SQLite-backed HTTP service](examples/sqlite-http/README.md) |
| Build for another platform | `native/aila targets` · [Linux, Windows, and macOS support](tech_doc/BACKLOG-MULTIPLATFORM-BUILD.md) |

[Language syntax](tech_doc/SYNTAX.md) · [Standard library](stdlib/README.md) · [Files and sockets](tech_doc/IO.md) · [Calling C and C++](tech_doc/FFI.md)

## License

Aila is available under the [Apache License 2.0](LICENSE).
