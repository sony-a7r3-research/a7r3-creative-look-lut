# a7r3-creative-look-lut — 创意外观（FL2 / FL3）逆向与 CamCore 3D LUT 工具链

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Target: ILCE-7RM3 FW 3.10](https://img.shields.io/badge/Target-Sony%20A7R%20III%20%28FW%203.10%29-orange.svg)](docs/fl2-fl3-porting-notes.md)
[![Python: 3.9+](https://img.shields.io/badge/Python-3.9%2B-green.svg)](pyproject.toml)

本仓库为 **Sony Alpha 7R III (`ILCE-7RM3`, FW `3.10`)** 创意外观（`FL2` / `FL3`）跨代色彩移植的离线逆向研究与硬件 3D LUT 编解码工具链。

它包含两部分核心能力：
1. **Sony `.ARW` 加密 `SR2SubIFD` 只读解析器**：实现与 `dcraw` `sony_decrypt` 一致的 128 字 LFSR 异或流密码与小端 TIFF 子目录解析，提取新一代机身（如 α7 V `ILCE-7M5`, `SonyModelID=407`）的 Creative Look（`FL2`、`FL3` 等 114 项标签、`0x780f` 276 字节非线性色相矩阵、`0x7805` 色调曲线），并与 α7R III（`SonyModelID=362`）的 13 项 Creative Style 做精确差分。
2. **A7R3 CamCore 硬件 `5×9×9`（405 点 / 1,620 字节）3D LUT 编解码器**：完整复现 RTOS `av-cam.bin`（`0x63ac7d8a` `LutBuildOrCopy`、`0x63e5e16e` 405 点置换表、`0x63bcf92c` `CamCoreLutUpdate`）的有符号 7-bit 三通道打包、黑/白端点保护及 **8-Bank 三维奇偶交织（Parity Interleaving）** 硬件存储布局。

> [!IMPORTANT]
> **零专有二进制声明**：本仓库不包含任何索尼固件镜像（`av-cam.bin`、`libObj.so`）或相机样片（`.ARW` / `.JPG`）。所有单元测试与离线校验均通过闭式数学模型与内存合成样张在本地 100% 独立运行。

---

## 免责声明

> 大家请以学习为目的使用本仓库⚠️⚠️⚠️⚠️，[安全研究法律边界与合规须知](./DISCLAIMER.md#法规与合规参考)
>
> 本仓库的所有内容仅供学习和参考之用，禁止用于商业用途。任何人或组织不得将本仓库的内容用于非法用途或侵犯他人合法权益。本仓库所涉及的固件分析、系统逆向与硬件接口研究技术仅用于个人合法自有设备上的学习与研究，不得用于未经授权侵入或破坏他人设备、绕过技术保护措施、提取或传播第三方专有固件或其他非法行为。对于因使用本仓库内容而引起的任何法律责任、硬件损坏（变砖）、数据丢失或保修失效，本仓库及作者不承担任何责任。使用本仓库的内容即表示您同意本免责声明的所有条款和条件。
>
> 点击查看更为详细的免责声明。[点击跳转](./DISCLAIMER.md)

---

## 设计概览

跨代相机平台在色彩管线架构上存在底层算子差异（例如新一代机身的 Creative Look 引入了 `276` 字节非线性色相矩阵 `0x780f`，无法仅靠修改早期机型的线性参数槽直接映射），而直接静态改写并烧录 RTOS 固件镜像 `av-cam.bin` 又会带来极高的硬件风险。`a7r3-creative-look-lut` 将跨代色彩还原拆解为纯离线净室研究与确定性硬件编码验证两个阶段。

工具链首先在宿主机侧完整解析 `.ARW` 原始文件中的加密 `SR2SubIFD` 元数据块，定量提取新一代色彩预设的曲线与色相变换特征；随后严格对齐目标平台 BIONZ X RTOS 内置 `CamCore` 硬件 3D LUT 引擎的数据契约——包括 `5×9×9`（405 点）非均匀亮度/色度采样网格、黑白端点零偏置约束、有符号 7-bit 量化以及面向单周期三线性插值的 8-Bank 奇偶交织布局——实现位级无损的双向编解码与网格拟合。

所有算子与硬件打包布局均通过闭式数学模型与往返测试在离线环境完成验证；在跨核色彩缓冲区生命周期归属与纯内存（RAM）可逆加载方案闭合前，工具链保持纯离线研究边界，不生成任何修改闪存固件的刷机产物。

---

## 系统架构与硬件管线

### 1. 供体 `.ARW` 解密与 A7R3 机内 3D LUT 硬件通路

```mermaid
flowchart TD
    subgraph Donor["供体色彩参考系 (ILCE-7M5 ARW / Imaging Edge Edit)"]
        D1["Sony .ARW (IFD0 0xc634 -> SR2Private)"] --> D2["0x7200 Offset / 0x7201 Len / 0x7221 Key"]
        D2 --> D3["sr2.decrypt (128-word LFSR XOR Stream Cipher)"]
        D3 --> D4["SR2SubIFD 0x74c0 预设表 (FL2 / FL3: 114 Tags)"]
        D4 --> D5["0x780f (276B 非线性色相矩阵) + 0x7805 (色调曲线)"]
    end

    subgraph Target["目标机身硬件管线 (ILCE-7RM3 FW 3.10)"]
        T1["Linux UI: viewUnified2.so / CautionConfig.so (13 项创意风格)"] --> T2["libObj.so @ 0xa7d184 (枚举 0x16d..0x17b -> RTOS cmd 0x4039, idx 0..14)"]
        T2 --> T3["RTOS av-cam.bin @ 0x63bc3944 / 0x63b963d6 (mode*2 + variant)"]
        T3 --> T4["LutBuildOrCopy @ 0x63ac7d8a -> 0x63ac7934 (5x9x9 = 405 点, Signed 7-bit)"]
        T4 --> T5["0x63e5e16e 奇偶置换表 -> 8 SRAM Banks (1,620 Bytes / 0x654)"]
        T5 --> T6["CamCoreLutUpdate @ 0x63bcf92c -> 0x63cbe37c (写入硬件 3D LUT 引擎)"]
    end

    D5 -. "色度配准与稀疏网格拟合 (ΔE00 + Gamma 0x40f0)" .-> T4
```

### 2. CamCore `5×9×9` 8-Bank 奇偶交织原理

CamCore ASIC 在进行三维三线性插值（Trilinear Interpolation）时，每个 `2×2×2` 单位立方体的 8 个顶点必须在同一时钟周期从 8 个独立 SRAM Bank 并行读出。固件 `0x63e5e16e` 处的 405 项 `u16` 置换表等价于三维坐标最低位奇偶路由：

$$\text{bank}(y, cb, cr) = ((y \bmod 2) \ll 2) \mid ((cb \bmod 2) \ll 1) \mid (cr \bmod 2)$$

- **网格采样轴**：
  - 亮度 `Y`（5 点）：`0, 64, 128, 192, 256`（`y=0` 负增量归零，`y=4` 正增量归零）
  - 色度 `Cb` / `Cr`（各 9 点）：`-128, -96, -64, -32, 0, +32, +64, +96, +128`（步长 `32`）
- **单点字格式（32-bit LE）**：`((high & 0x7F) << 16) | ((mid & 0x7F) << 8) | (low & 0x7F)`，每个分量有符号 7-bit（范围 `[-64, +63]`）。
- **8-Bank 分区字节偏移**：`0, 0x12c (300), 0x21c (540), 0x30c (780), 0x3cc (972), 0x494 (1172), 0x534 (1332), 0x5d4 (1492), 0x654 (1620)`。

---

## 目录结构

```text
a7r3-creative-look-lut/
├── LICENSE                         # MIT 许可证 + 第三方致谢 + 商标与硬件安全声明
├── Makefile                        # 离线单元测试与固件置换表比对入口
├── pyproject.toml                  # 标准 Python 包配置 (sony_lut)
├── README.md                       # 项目架构、使用方法与研究进展说明
├── docs/
│   └── fl2-fl3-porting-notes.md    # 供体差分结论、RTOS 地址表与四步 RAM-First 验证协议
├── scripts/
│   ├── compare_look_metadata.py    # 参数化供体/目标 ARW SR2SubIFD 风格标签对比工具
│   └── verify_lut_format.py        # 离线 / av-cam.bin 405 点 8-Bank 3D LUT 往返校验工具
├── src/
│   └── sony_lut/
│       ├── __init__.py             # 公共导出接口
│       ├── sr2.py                  # 只读 SR2SubIFD 流密码解密器与小端 TIFF IFD 解析器
│       ├── arw_looks.py            # SonyModelID (0xb001) 与 0x74c0 创意外观参数提取器
│       └── camcore_lut.py          # CamCore 5x9x9 有符号 7-bit 打包、奇偶置换与 8-Bank 编解码器
└── tests/
    ├── test_sr2_and_arw.py         # 流密码对合性、TIFF 类型解析与合成 ARW 提取单元测试
    └── test_camcore_lut.py         # 7-bit 钳位、2x2x2 立方体跨 Bank 不变量与 1,620B 往返测试
```

---

## 快速开始与测试指南

### 1. 运行完整离线测试套件（无需任何固件或 `.ARW` 文件）

```bash
make test
```

或直接调用 `unittest`：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 scripts/verify_lut_format.py --offline
```

### 2. 与解包后的 `av-cam.bin` 原厂映像做字节级交叉核验（可选）

若本地拥有自行从 ILCE-7RM3 FW 3.10 解包的 `av-cam.bin`（SHA-256 `35e3ff3f931fa725928ab8c7493d4b9842e1f90c3fa7b90ab4e23274256dd800`），可校验解析置换表与固件 `0x63e5e16e` 表项 100% 逐字吻合：

```bash
PYTHONPATH=src python3 scripts/verify_lut_format.py --av-cam /path/to/av-cam.bin
# 或者通过固件解包根目录环境变量：
A7R3_FW_ROOT=/path/to/verified-3.10 make verify-avcam
```

### 3. 对比供体（如 α7 V）与目标机身（α7R III）的 `.ARW` 创意外观标签

```bash
PYTHONPATH=src python3 scripts/compare_look_metadata.py \
  --donor-arw /path/to/ILCE-7M5_sample.ARW \
  --target-arw /path/to/ILCE-7RM3_sample.ARW \
  --json-out /tmp/look-diff.json
```

### 4. 在 Python 代码中调用 `sony_lut` 编解码硬件 3D LUT

```python
from itertools import product
from sony_lut import decode_lut_405, encode_lut_405, split_banks

# 生成 5x9x9 = 405 个逻辑网格点 (dY, dCb, dCr)，范围 [-64, +63]
identity_deltas = [(0, 0, 0) for _ in product(range(5), range(9), range(9))]

# 编码为 1,620 字节 CamCore 硬件载荷并拆分为 8 个 SRAM Bank
payload = encode_lut_405(identity_deltas)
banks = split_banks(payload)
assert len(payload) == 1620 and [len(b) for b in banks] == [300, 240, 240, 192, 200, 160, 160, 128]

# 无损逆置换解包回逻辑网格顺序
assert decode_lut_405(payload) == identity_deltas
```

---

## 研究进展与已知边界

| 里程碑 | 状态 | 验证证据 |
| --- | :---: | --- |
| 供体 α7 V (`ILCE-7M5`) `FL2`/`FL3` 参数解密与差分 | 已完成 | 114 个标签中定位 7 项差异；提取 276B `0x780f` 非线性色相矩阵并确认 A7R3 全系 13 项风格缺失 `0x780f` |
| Linux `libObj.so` → RTOS `0x4039` 枚举转换验证 | 已完成 | `0xa7d184` 主机 ARM 仿真覆盖 `0x16d..0x17b` 共 15 个有效槽位及越界拒绝分支 |
| RTOS `av-cam.bin` 405 点 8-Bank 3D LUT 格式逆向与往返校验 | 已完成 | `0x63ac7d8a` / `0x63e5e16e` / `0x63bcf92c` 全部打通，405 点打包/解包与 1,620B 8-Bank 划分无损往返通过 |
| 实时取景 vs. 直出 JPEG 缓冲区归属与局部 RAM 扰动实机试验 | 待开展 | 详见 [docs/fl2-fl3-porting-notes.md](docs/fl2-fl3-porting-notes.md) 第三节四步安全验证协议 |
| `FL2` / `FL3` 色卡 $\Delta E_{00}$ 联合拟合与机身菜单挂载 | 待开展 | 需先完成 `5×9×9` 稀疏网格与 `0x40f0` 外部 Gamma 协同拟合评估 |

### 已知限制
1. **严禁直接照搬 `.ARW` 标签字节**：A7R3 的创意风格管线不消费 `0x780f`（276B 矩阵），且 `0x7805` 曲线横坐标定义与新一代机型不同，必须通过色度学拟合映射为 CamCore 硬件 3D LUT + Gamma。
2. **网格密度与位深边界**：A7R3 硬件 3D LUT 为 `5×9×9`（405 点）且增量为有符号 7-bit（`-64..+63`），大幅度非线性色相旋转需配合前置色彩矩阵或外部 Gamma 共同分担，以避免高饱和区钳位或暗部色带。

---

## 致谢与许可证

- `src/sony_lut/sr2.py` 与 `src/sony_lut/arw_looks.py` 基于 [`751K/sony-a7m5-looks`](https://github.com/751K/sony-a7m5-looks)（MIT License）整理重构，`SR2SubIFD` 流密码算法最初源自 Dave Coffin 的 `dcraw`。
- 本仓库采用 [MIT License](LICENSE) 开源。
