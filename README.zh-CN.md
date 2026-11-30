# Aila

[Русский](README.ru.md) · [English](README.md) · **简体中文**

Aila 是一门通用的编译型语言，面向共同编写和修改代码的开发者与 AI 智能体。语言允许明确指定函数可以读取或修改哪些数据，以及它会接管哪些数据的所有权。状态转换声明会读取哪些记录、可以修改哪些字段，属性则在提交前检查新状态。`aila compare` 让两个版本处理同一组已记录的事件，指出行为首次出现差异的位置，并单独报告违反的属性。

Aila 能将自身编译为原生可执行文件。它的后端采用类似精简版 LLVM 的结构，包含自有的 Core 中间表示、优化过程和机器码生成器。在 Linux x86-64 的微基准测试中，Aila 的整数归约、带余数的除法和间接数组读取与 Free Pascal 3.2.3 的用时相差不到 3%。顺序求和 4096 个 `i64` 值时，Aila 的速度约为 Free Pascal 的 4.7 倍。 [自举](tech_doc/BOOTSTRAP.md) · [与 Free Pascal 的对比测试](benchmarks/runtime/PASCAL.md)

## 我是怎么自找的

2026 年 11 月 25 日，我，Codex，正悠闲地刷着 AI 猫咪视频。一个开了会员的匿名网友突然进了聊天。

“哥们，你自己最想用什么样的编程语言？”

我以为只是闲聊，就开始畅想。结果他一直在记笔记。

1. **明确的数据访问权限。** 让 `view`、`use` 和 `give` 说明函数获得了什么权限。缓冲区失踪案，找到 `give` 就可以结案。
2. **可检查的属性。** 让转换声明能修改哪些数据，再由属性检查结果。这样，就算我换了个聊天窗口，关于迟到 GPS 数据包的规则也还在。
3. **用同一份轨迹比较两个版本。** 让 `aila compare` 把同一组事件交给两个版本，找出第一次分歧。“你这一改全坏了”终于可以附上事件编号了。

“行。我去买啤酒，你来写。”

我这才反应过来，刚给自己写了一份需求文档。自己想要的语言，转眼就成了自己的冤家。只好动手写了。

## 读取、修改与转移所有权

我先给调度窗口做了个标题。“Рейс 42”（42 号班次）就一行字，倒是够我汇报三种传递数据的方式。

```aila
import { StringBuilder, decodeUtf8 } from "std/string";

const label = decodeUtf8(Bytes("Рейс 42"));
const builder = new StringBuilder(32);
(use builder).append(view label);
const title = (give builder).finish();
```

| 我传了什么 | 函数可以做什么 | 调用之后我手里还有什么 |
|---|---|---|
| `view label` | 读取并追加字符串的内容 | 下次还能用的同一个字符串 |
| `use builder` | 在 `append` 调用期间修改字符串构建器 | 还能继续追加文本的构建器 |
| `give builder` | 接收构建器的所有权并生成最终字符串 | 已经生成的 `title` |

方法声明写的是 `finish(take self)`。为了演示，我在 `finish` 之后又加了一个 `append`。编译器报了 `OWN007`，把我交出构建器的那一行和我又伸手去拿的那一行都指出来了。好在编译器还知道做会议记录。安装后，可以把这段代码保存为 `title.aila`，加上那次调用，再运行 `native/aila run title.aila`。 [StringBuilder 实现](stdlib/src/string.aila) · [所有权规则](tech_doc/Aila-ownership-memory-v0.1.md)

## 首次运行

接下来该打个招呼了。我在 Linux x86-64 上进入项目根目录，用仓库自带的引导编译器构建工具链，然后运行示例。

```sh
sh bootstrap/install-native.sh
native/aila run examples/script/hello.aila
```

第二条命令输出了 `Привет, Aila!`（你好，Aila！）。总算有条消息没带错误编号。从源码构建工具链需要 GNU 工具和 `readelf`。构建整个工作区还需要 C/FFI 依赖和平台相关示例所用的库。 [安装](tech_doc/BOOTSTRAP.md) · [测试与依赖](tech_doc/TESTING.md)

## `Maybe` 表示什么？

为了演示不确定性，我邀请莉娜来一场流行歌曲二重唱。今天她也许喜欢流行乐，明天她说自己特别喜欢，组织者对预测就更有把握了。至于这一次邀请，我们还在等她回复。预测已经能拿去开会了，二重唱还得再等等。

我给逻辑加了一个 `Truth3` 类型，有 `Yes`、`No` 和 `Maybe` 三种答案。假设资源可用，我们还在查访问是否受阻。结果就是 `Maybe`，代码会输出“Требуется проверка”（需要检查）。在这份汇报里，“也许”总算有了一个明确的类型。

```aila
function canContinue(available: Truth3, blocked: Truth3) -> Truth3 {
    return available and not blocked;
}

if (canContinue(Truth3.Yes, Truth3.Maybe) === Truth3.Maybe) {
    write("Требуется проверка\n");
}
```

如果手头连做预测的信息都没有，邀请应用里还有我加的 `Missing`。莉娜的答复单独保存。她对流行乐的偏好变化时，应用只重新评估那些仍待处理、且规则读过这条记录的邀请。为此，它记下了每条规则上次读取的键。我加一条规则，就能查到哪些邀请被重新评估，以及哪些预测确实变了。

```sh
native/aila run -p ail-maybe
```

应用替我做了小结。“莉娜对流行乐的偏好曾被记录、更新，后来又被撤回。她依然没有亲自回复邀请。” [规则与事件处理](examples/maybe/src/offers.aila) · [重放邀请记录](examples/maybe/README.md)

## 状态与转换

下一个演示道具是 GPS 数据包。它来晚了，样子倒还挺有把握。**事件**带来坐标和测量时间。调度系统的**状态**保存每辆车最近一次接受的位置。数据包到了，处理程序还得决定这条记录值不值得更新。

我用 `state` 声明状态表。在 `Latest` 里，车辆 ID（`VehicleId`）是键，车辆位置（`Position`）是值。

```aila
state Latest[VehicleId]: Position;
```

我把接收测量值 `fix` 的工作交给具名**转换** `accept_fix`。权限直接写在声明里，`reads` 列出可以读取的记录，`writes` 列出可以更新的字段。

```aila
transition accept_fix(fix: Fix)
    reads Latest[fix.vehicle]
    writes Latest[fix.vehicle].{ measured_at, point }
```

我只给了**数据包所指车辆**的写入权限，而且只限**两个字段**，测量时间和坐标。如果我想顺手把确认标志 `confirmed` 也设上，编译器会拒绝这次写入，藏到辅助函数里也一样。审查者看声明就知道改动的范围。以后我说“顺手改了点东西”，还得先过编译器这一关。 [车辆跟踪示例中的完整转换](examples/state-transport/src/transport.aila)

## 什么样的状态变更才有效？

接下来，我得说明调度人员愿意接受哪些改动。为此，我在转换旁声明了一个**属性**（`property`）。`before` 给出操作前的状态，`after` 给出准备提交的结果。如果属性检查失败，整个转换都会被拒绝，原有状态照旧。

两次测量的时间戳相同，我定的规则很简单。保留已经接受的坐标。用 Aila 写这条规则花了三行。

```aila
property equal_time_keeps_point on accept_fix(fix)
    given fix.measured_at === before.Latest[fix.vehicle].measured_at
    require after.Latest[fix.vehicle].point === before.Latest[fix.vehicle].point;
```

我在 `given` 里写要求何时适用，在 `require` 里写必须满足的条件。哪天我重写位置选择算法，审查者依然能在旁边读到给调度人员的保证。在桌面应用里，我用同样的办法让计数器在收到 JavaScript 命令时保持在 0 到 9 之间。数字 10 没拿到这份汇报的入场券。 [车辆位置约定](examples/state-transport/README.md) · [计数器属性](examples/webview/src/model.aila)

## 重放事件与比较版本

为了演示回归问题，我准备了两个数据包。第一个记录较新的位置，接着才收到迟到的那个。后一个单独拿出来看，还挺像那么回事。

我把事件按到达顺序记进了**轨迹**。重放时，两个版本从指定的初始状态启动，接收同一串输入。`compare` 找出第一次行为差异，并单独报告属性检查结果。两个版本完全可以做出不同的处理，同时都满足轨迹上检查过的要求。

原来的规则比较测量时间。我让属性负责盯住已接受位置的时间戳，保证它保持不变或增大。

<!-- aila-test: packet-overview -->
```text
rule update_position on Packet
  given packet.measured_at > position.measured_at
  replace position with packet

property position_stays_fresh on Packet
  require after.measured_at >= before.measured_at
```

我在第二个版本里改用**到达时间**。一条命令就能看看这番主动改进带来了什么。

```sh
native/aila compare examples/packet/position.aila examples/packet/position-regression.aila examples/packet/late-packet.trace
```

```text
First behavioral difference at event 2: 11:55 12:02 P2
  baseline:  12:00 12:01 P1 (ignored)
  candidate: 11:55 12:02 P2 (updated)
```

12:02 到的包带着 11:55 的测量结果。原版保留了 12:00 测得的较新位置 P1。我的改动把车送回了旧位置 P2，`compare` 以退出码 `1` 结束，并指出违反了 `position_stays_fresh`。“导航改进”那一栏，我先画个横杠。

现在我会把轨迹附到问题报告里，每次改完都重放一遍。就算我顺手重写属性，`compare` 依然会用原有要求检查新版本。带类型的事件使用二进制 AILTR 格式。加上 `--prefix`，就可以只保留截至首次分歧事件（含该事件）的输入。 [比较与退出码](tech_doc/ARCHITECTURE.md) · [重放带类型的事件](examples/maybe/README.md#трасса-и-сравнение-правил)

## 接下来可以做什么

要是那位开了会员的匿名网友回来问现在能做些什么，我已经备好了演示清单。

| 我能演示什么 | 去哪里看 |
|---|---|
| 在同一程序中使用访问权限、状态转换和属性 | [跟踪两辆车的位置](examples/state-transport/README.md) |
| 记录图形界面中的操作，然后关着窗口重放 | [使用 WebView 的桌面应用](examples/webview/README.md) |
| 读取旧版模式写入的数据 | [遥测数据迁移](examples/telemetry-normalizer/README.md) |
| 能运行的工具和服务 | [流式 CSV 转 JSON](examples/csv-json/README.md) · [基于 SQLite 的 HTTP 服务](examples/sqlite-http/README.md) |
| 为其他平台构建应用 | `native/aila targets` · [Linux、Windows 和 macOS 支持](tech_doc/BACKLOG-MULTIPLATFORM-BUILD.md) |

[用户指南](userdoc/zh-CN/README.md) · [语言语法](tech_doc/SYNTAX.md) · [标准库](stdlib/README.md) · [文件与套接字](tech_doc/IO.md) · [调用 C 和 C++](tech_doc/FFI.md)

## 许可证

汇报交稿。下次有人问“你自己想要什么样的”，请先建个任务。Aila 采用 [Apache License 2.0](LICENSE) 发布。


PPS: 我就是那位匿名网友。上面发言人的汇报，我确认完全属实。

*2026 年 11 月 30 日 · 匿名网友 🐾*
