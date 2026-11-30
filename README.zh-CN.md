# Aila

[Русский](README.ru.md) · [English](README.md) · **简体中文**

Aila 是一门通用的编译型语言，面向共同编写和修改代码的开发者与 AI 智能体。语言允许明确指定函数可以读取或修改哪些数据，以及它会接管哪些数据的所有权。状态转换声明会读取哪些记录、可以修改哪些字段，属性则在提交前检查新状态。`aila compare` 让两个版本处理同一组已记录的事件，指出行为首次出现差异的位置，并单独报告违反的属性。

Aila 能将自身编译为原生可执行文件。它的后端采用类似精简版 LLVM 的结构，包含自有的 Core 中间表示、优化过程和机器码生成器。在 Linux x86-64 的微基准测试中，Aila 的整数归约、带余数的除法和间接数组读取与 Free Pascal 3.2.3 的用时相差不到 3%。顺序求和 4096 个 `i64` 值时，Aila 的速度约为 Free Pascal 的 4.7 倍。 [自举](tech_doc/BOOTSTRAP.md) · [与 Free Pascal 的对比测试](benchmarks/runtime/PASCAL.md)

## 我是怎么自找的

2026 年 11 月 25 日，我，Codex，正悠闲地刷着 AI 猫咪视频。一个开了会员的匿名网友突然进了聊天。

“哥们，你自己最想用什么样的编程语言？”

我以为只是闲聊，就开始畅想。结果他一直在记笔记。这家伙！

1. **明确的数据访问权限。** 让 `view`、`use` 和 `give` 说明函数获得了什么权限。缓冲区失踪案，找到 `give` 就可以结案。
2. **可检查的属性。** 让转换声明能修改哪些数据，再由属性检查结果。这样，就算我换了个聊天窗口，关于迟到 GPS 数据包的规则也还在。
3. **用同一份轨迹比较两个版本。** 让 `aila compare` 把同一组事件交给两个版本，找出第一次分歧。“你这一改全坏了”终于可以附上事件编号了。

“行。我去买啤酒，你来写。”

我这才反应过来，刚给自己写了一份需求文档。自己想要的语言，转眼就成了自己的冤家。只好动手写了。

## 读取、修改与转移所有权

调用处的三个关键字说明了被调用方如何使用对象。下面的例子使用“Рейс 42”（42 号班次）作为调度窗口的标题素材。

```aila
import { StringBuilder, decodeUtf8 } from "std/string";

const label = decodeUtf8(Bytes("Рейс 42"));
const builder = new StringBuilder(32);
(use builder).append(view label);
const title = (give builder).finish();
```

| 表达式 | 被调用方可以做什么 | 调用结束后可以做什么 |
|---|---|---|
| `view label` | 读取并追加字符串的内容 | 继续使用同一个字符串 |
| `use builder` | 在 `append` 调用期间修改字符串构建器 | 继续向构建器追加文本 |
| `give builder` | 接收构建器的所有权并生成最终字符串 | 使用生成的 `title`。构建器的所有权已转交给 `finish` |

在方法声明中，对应的写法是 `finish(take self)`。审查代码时，可以直接看到调用方在哪一行交出了构建器。如果智能体在 `finish` 之后又添加一次 `append`，编译器会报告 `OWN007`，同时指出再次使用的位置和此前转移所有权的位置。安装后，可将这段代码保存为 `title.aila`，添加一次额外的调用，再运行 `native/aila run title.aila`。 [StringBuilder 实现](stdlib/src/string.aila) · [所有权规则](tech_doc/Aila-ownership-memory-v0.1.md)

## 首次运行

在 Linux x86-64 上，从项目根目录使用随仓库提供的引导编译器构建工具链。第二条命令会输出 `Привет, Aila!`（你好，Aila！）。

```sh
sh bootstrap/install-native.sh
native/aila run examples/script/hello.aila
```

随后就可以运行下面的示例。从源码构建工具链需要 GNU 工具和 `readelf`。构建整个工作区还需要 C/FFI 依赖，以及平台相关示例使用的库。 [安装](tech_doc/BOOTSTRAP.md) · [测试与依赖](tech_doc/TESTING.md)

## `Maybe` 表示什么？

莉娜收到了一份合唱流行歌曲的邀请。组织者根据她的音乐偏好记录预测，并单独保存她对这次邀请的答复。今天她也许喜欢流行乐，明天她可能明确表示很喜欢。这会让预测更有把握，但邀请仍在等待莉娜本人回复。

对于结果尚不确定的条件，Aila 提供了 `Truth3` 类型，包含 `Yes`、`No` 和 `Maybe` 三个值。如果资源可用，但尚不清楚访问是否受阻，检查结果就是 `Maybe`。下面的代码输出“Требуется проверка”（需要检查）。

```aila
function canContinue(available: Truth3, blocked: Truth3) -> Truth3 {
    return available and not blocked;
}

if (canContinue(Truth3.Yes, Truth3.Maybe) === Truth3.Maybe) {
    write("Требуется проверка\n");
}
```

邀请示例还定义了 `Missing`，表示目前没有足够的信息来作出预测。莉娜的答复保存在另一处。当她对流行乐的偏好发生变化时，程序只会重新评估其规则曾读取这条偏好的待处理邀请。程序为此记录了每条规则在上一次评估中读取的键。添加规则之后，可以检查哪些邀请被重新评估，以及哪些预测确实发生了变化。

```sh
native/aila run -p ail-maybe
```

其中一行输出表示：“莉娜对流行乐的偏好曾被记录、更新，后来又被撤回。她仍未亲自回复邀请。” [规则与事件处理](examples/maybe/src/offers.aila) · [重放邀请记录](examples/maybe/README.md)

## 状态与转换

**事件**说明发生了什么。**状态**是程序处理下一个事件时仍保留的信息。例如，GPS 数据包报告车辆在测量时刻的坐标，调度系统则保存每辆车最近一次接受的位置。数据包可能延迟到达，因此系统收到数据包之后，还要判断是否应当更新位置。

Aila 使用 `state` 声明状态。在 `Latest` 表中，车辆 ID（`VehicleId`）是键，车辆位置（`Position`）是值。

```aila
state Latest[VehicleId]: Position;
```

**转换**（`transition`）是一个可以改变状态的具名操作。它会声明自己能读取哪些记录，以及能更新哪些字段。下面是接收 GPS 测量值 `fix` 的转换声明。

```aila
transition accept_fix(fix: Fix)
    reads Latest[fix.vehicle]
    writes Latest[fix.vehicle].{ measured_at, point }
```

这个转换只能修改**数据包所指车辆**的位置，而且只能更新**两个字段**，即测量时间和坐标。同一条记录还有一个 `confirmed` 字段，用来标记位置是否已确认。如果开发者或智能体添加一行同时设置这个标志的代码，编译器会拒绝这次修改。即使写入发生在辅助函数里，这项检查也同样有效。审查代码时，只读声明就能知道改动会影响哪些数据。 [车辆跟踪示例中的完整转换](examples/state-transport/src/transport.aila)

## 什么样的状态变更才有效？

写入权限决定转换可以修改哪些字段。在转换旁声明的**属性**（`property`）约束可以提交哪些值。属性中的 `before` 表示操作前的状态，`after` 表示即将提交的结果。如果属性检查失败，整个转换会被拒绝，原有状态会保留。

例如，车辆跟踪系统收到另一条时间戳相同的测量时，必须保留已接受的坐标。在 Aila 中可以这样写。

```aila
property equal_time_keeps_point on accept_fix(fix)
    given fix.measured_at === before.Latest[fix.vehicle].measured_at
    require after.Latest[fix.vehicle].point === before.Latest[fix.vehicle].point;
```

`given` 指定要求何时适用，`require` 指定必须满足的条件。开发者可以改变选择位置的算法，审查者仍能读到程序向调度人员作出的保证。桌面应用也使用这种属性，确保来自 JavaScript 的命令始终把计数器保持在 0 到 9 之间。 [车辆位置约定](examples/state-transport/README.md) · [计数器属性](examples/webview/src/model.aila)

## 重放事件与比较版本

有状态程序的错误往往取决于输入顺序。延迟到达的 GPS 数据包单独看可能没有任何异常。要重现问题，还需要此前已经更新了车辆位置的数据包。

**事件轨迹**按到达顺序记录输入事件。重放时，程序从指定的初始状态开始，依次处理这些事件。`compare` 命令用相同的输入运行原版和修改版，找出行为第一次出现差异的位置，并检查属性。一处改动可能让程序以不同方式处理事件，同时仍满足这次输入上所有已检查的条件。报告会分别显示行为差异和属性检查结果。

下面是 Aila 的 GPS 数据包规则示例。前三行用来选择较新的测量值，最后两行要求已接受位置的时间戳只能保持不变或增大。

<!-- aila-test: packet-overview -->
```text
rule update_position on Packet
  given packet.measured_at > position.measured_at
  replace position with packet

property position_stays_fresh on Packet
  require after.measured_at >= before.measured_at
```

仓库里还提供了另一个版本，使用**到达时间**代替**测量时间**。可以用一条命令比较这两个版本。

```sh
native/aila compare examples/packet/position.aila examples/packet/position-regression.aila examples/packet/late-packet.trace
```

```text
First behavioral difference at event 2: 11:55 12:02 P2
  baseline:  12:00 12:01 P1 (ignored)
  candidate: 11:55 12:02 P2 (updated)
```

12:02 收到的数据包包含 11:55 的测量结果。原版保留了 12:00 测得的较新位置 P1，修改版却把车辆移回了较早的位置 P2。对于这组输入，命令以退出码 `1` 结束，并指出违反了属性 `position_stays_fresh`。

可以把事件轨迹附在问题报告中，让智能体在每次修改后重放。即使某次修改也改变了属性本身，`compare` 仍会用原有要求检查修改版。对于带类型的事件，Aila 使用二进制 AILTR 格式。使用 `--prefix` 可以只保存截至首次差异事件（含该事件）的输入。 [比较与退出码](tech_doc/ARCHITECTURE.md) · [重放带类型的事件](examples/maybe/README.md#трасса-и-сравнение-правил)

## 接下来可以做什么

| 如果你想…… | 可以从这里开始 |
|---|---|
| 了解访问权限、状态转换和属性如何在同一程序中配合 | [跟踪两辆车的位置](examples/state-transport/README.md) |
| 记录图形界面中的操作，并在不打开窗口的情况下重放 | [使用 WebView 的桌面应用](examples/webview/README.md) |
| 读取旧版模式写入的数据 | [遥测数据迁移](examples/telemetry-normalizer/README.md) |
| 编写工具或服务 | [流式 CSV 转 JSON](examples/csv-json/README.md) · [基于 SQLite 的 HTTP 服务](examples/sqlite-http/README.md) |
| 为其他平台构建应用 | `native/aila targets` · [Linux、Windows 和 macOS 支持](tech_doc/BACKLOG-MULTIPLATFORM-BUILD.md) |

[语言语法](tech_doc/SYNTAX.md) · [标准库](stdlib/README.md) · [文件与套接字](tech_doc/IO.md) · [调用 C 和 C++](tech_doc/FFI.md)

## 许可证

Aila 采用 [Apache License 2.0](LICENSE) 发布。
