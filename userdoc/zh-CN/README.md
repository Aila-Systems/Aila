# Aila 用户指南

[Русский](../ru/README.md) · [English](../en/README.md) · **简体中文**

本指南用同一个 `hello-aila` 示例，带你从源码构建编译器、创建应用，再为应用添加一个库。

## 构建编译器

在 Linux x86-64 上构建需要 Git、Bash、GNU 工具（包括 `tar` 和 `sha256sum`）、util-linux 提供的 `flock` 以及 binutils 提供的 `readelf`。

```sh
git clone https://github.com/Aila-Systems/Aila.git
cd Aila
sh bootstrap/install-native.sh
export PATH="$PWD/native:$PATH"
aila run examples/script/hello.aila
```

首次构建时，仓库自带的引导编译器从 Aila 源码构建出新的 `ailac`。安装脚本让编译器重新构建自身，并逐字节比较最后两代产物。构建完成的编译器位于 `target/native/ailac`，同目录还装有包构建工具 `aila-build`、格式化工具 `aila-fmt` 和标准库。将 `native/` 加入 `PATH` 后，就可以用 `aila` 命令调用这些工具。

最后一条命令应输出 `Привет, Aila!`（你好，Aila！）。运行 `aila targets` 可以查看可用的构建目标。 [自举与安装](../../tech_doc/BOOTSTRAP.md) · [平台支持](../../tech_doc/BACKLOG-MULTIPLATFORM-BUILD.md)

## 创建第一个项目

继续在同一个终端操作。在 Aila 仓库旁新建一个 `aila-tour` 目录，用来存放应用和它依赖的库。

```sh
mkdir ../aila-tour
cd ../aila-tour
aila new hello-aila
cd hello-aila
aila check
aila build
aila run
```

生成的应用会输出 `Hello, Aila!`。`check` 检查代码，`build` 生成可执行文件 `target/debug/hello-aila`，`run` 构建并启动应用。运行 `aila build --release` 可以在 `target/release/hello-aila` 生成优化后的可执行文件。应用的参数放在 `--` 后面，例如 `aila run -- one two`。

## 项目结构

运行 `aila new` 后，项目包含清单文件和源文件。测试和构建产物会在后续步骤中加入。

```text
hello-aila/
├── aila.toml
├── src/
│   └── main.aila
├── tests/        # 编写测试时创建
└── target/       # 由构建工具生成
```

- `aila.toml` 在 `[package]` 中声明包名和版本，在 `[dependencies]` 中声明依赖。
- `src/main.aila` 是应用入口。模板最后一行会调用 `main()`。
- `src/lib.aila` 是库的公开入口。`aila new greeting --lib` 会创建包含此文件的库。
- `tests/` 存放独立的测试。`aila test` 从包根目录为每个 `.aila` 测试文件启动单独的进程。测试输入可以放在 `tests/fixtures/`。
- `target/` 存放构建产物和缓存。将该目录加入 `.gitignore`。

## 导入与包依赖

### 本地文件与标准库

在 `hello-aila` 中创建 `src/label.aila`。

```aila
export function showLabel() {
    write("Answer: ");
}
```

`export` 允许其他文件导入这个函数。`./label.aila` 相对于包含 `import` 的源文件。Aila 自带 `std/...` 模块，可以直接导入。 [语法参考](../../tech_doc/SYNTAX.md) · [标准库](../../stdlib/README.md)

### 本地包

在应用旁创建一个库，并把它添加为应用的依赖。

```sh
cd ..
aila new greeting --lib
cd hello-aila
aila add --path ../greeting
aila tree
```

`aila add` 从库的清单读取名称 `greeting`，然后把以下条目加入 `hello-aila/aila.toml`。也可以手动添加相同的条目。

```toml
[dependencies]
greeting = { path = "../greeting" }
```

`path` 相对于应用清单所在的目录。左边的键 `greeting` 是导入时使用的名称。模板生成的 `greeting/src/lib.aila` 已经导出了返回 `42` 的 `answer()` 函数。用以下代码替换 `hello-aila/src/main.aila` 的内容。

```aila
import { answer } from "greeting";
import { showLabel } from "./label.aila";
import { writeI64 } from "std/io";

function main() {
    showLabel();
    writeI64(0, answer());
    write("\n");
}

main();
```

现在运行 `aila run` 会输出 `Answer: 42`。`aila tree` 会显示包依赖图。如果库来自另一个仓库，请先获取一份本地副本，再让 `path` 指向包含该库 `aila.toml` 的目录。

要验证这些代码能一起工作，请在应用中创建 `tests/greeting.aila`。

```aila
import { answer } from "greeting";
import { assertEqual } from "std/test";

assertEqual(42, answer(), Bytes("greeting.answer"));
```

```sh
aila test
aila fmt --check
```

### 按版本选择依赖

要使用已发布的版本，可通过 `source` 指定本地发布目录。以本例为例，将库的清单和 `src/` 放到相对于 `hello-aila` 的 `../releases/greeting/0.1.0/` 中。然后替换现有 `[dependencies]` 中的 `greeting` 条目。

```toml
[dependencies]
greeting = { version = "0.1", source = "../releases" }
```

`aila build` 会选择兼容版本并写入 `aila.lock`。请把锁文件提交到 Git。之后可用 `aila build --locked --offline` 检查锁定的依赖图和校验和，并使用本地来源构建。导入语句仍然使用 `from "greeting"`。 [版本范围](../../tech_doc/SYNTAX.md#зависимости-по-версии) · [锁定依赖](../../tech_doc/BOOTSTRAP.md#фиксация-версий)

### 工作区

要把应用和库放在一起构建，请在它们的上级目录 `aila-tour` 中创建 `aila.toml`。每个成员仍保留自己的包清单。

```toml
[workspace]
members = ["hello-aila", "greeting"]
```

在 `aila-tour` 中运行 `aila build --workspace`、`aila test --workspace` 或 `aila run -p hello-aila`。`members` 列出工作区命令要处理的包，应用的库依赖仍在应用自己的 `[dependencies]` 中声明。 [工作区](../../tech_doc/BOOTSTRAP.md#рабочие-пространства)

## 应用示例

点击示例可查看命令、输入数据和系统依赖。除非示例另有说明，请从 Aila 仓库根目录运行其中的命令。

| 示例 | 演示内容 |
|---|---|
| [CSV 转 JSON](../../examples/csv-json/README.md) | 从文件或标准输入流式读取 CSV，转换为 JSON，并在成功后发布输出文件。 |
| [使用 SQLite 的 HTTP 服务](../../examples/sqlite-http/README.md) | 通过本地 HTTP API 写入和查询 JSON 对象，保存到 SQLite，并在冲突时回滚事务。构建需要 SQLite 和 libffi 的头文件。 |
| [使用 WebView 的桌面应用](../../examples/webview/README.md) | 用 HTML 和 JavaScript 控制计数器，记录操作，并在不打开窗口的情况下重放。运行窗口需要显示环境和 WebKitGTK。 |
| [TCP 可用性监控](../../examples/monitor/README.md) | 检查端口，按规则创建和关闭故障事件，记录结果并重放通知。 |
| [跟踪两辆车的位置](../../examples/state-transport/README.md) | 从 AILTR 轨迹更新带类型的状态，并检查时间戳相同或测量延迟到达时的规则。 |
| [比较 GPS 规则](../../examples/packet/README.md) | 用两个版本的规则重放同一份轨迹，找出行为分歧的事件及违反的属性。 |
| [DataFrame 格式转换](../../examples/dataframe-convert/README.md) | 使用同一套数据模式，在 CSV、JSONL、XML、分隔文本和二进制格式之间转换表格。 |
| [后台任务队列](../../examples/job-queue/README.md) | 通过有界队列在任务之间传递缓冲区，并演示发送方如何等待队列腾出空间。 |
| [遥测数据迁移](../../examples/telemetry-normalizer/README.md) | 读取旧版 AILTR 数据模式，应用生成的迁移逻辑，并为不同目标使用条件导入。 |
