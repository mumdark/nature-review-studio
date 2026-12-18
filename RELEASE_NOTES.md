# Release Notes — v1.4.2

**简体中文（默认）** · [English](RELEASE_NOTES_EN.md)

## v1.4.2 (2026-12-17)

- 新增可执行的版本选择脚本，支持精确标签、完整 SHA、本地快照、离线使用及 1.4.1 旧版目录。
- 安装和切换前验证发行资源及 SHA-256 清单。按提交缓存快照，校验后原子切换，失败时回退。增加本地 Git 流程测试。
- 修正 macOS 上 Windows 版 lxml 遮挡原生渲染依赖的问题。

### 2026-12-12 初始更新

- 与 nature-plot-studio 对齐：每次审稿、回复或知识入库任务开始前检查 GitHub `main`，按提交 SHA 选择完整仓库快照，批量和组合任务共用一个版本。
- 新增 `skill/references/upstream-sync.md`，定义独立临时缓存、完整快照校验、就绪后切换、保留旧版本、离线回退和指定版本规则。
- 明确 `skill/` 入口与仓库根目录 `scripts/`、`knowledge/` 的对应关系，每次脚本调用使用所选版本的 `NRS_ROOT`，产物和用户知识快照写入用户项目。
- 修正相关指令中的旧 `build/pipeline/` 路径；原有 `update` 接口继续负责 PRF 入库和蒸馏。
- 将版本等附加 frontmatter 字段归入 `metadata`，与标准 skill 格式及 plot 的版本声明方式一致；安装检查包含新增同步说明。

## v1.4.1 (2026-07-14)

### 与 V1.4.0 相比

- **cases.jsonl 不再随发布版带**（138 MB → 0）。运行时从不读 cases.jsonl（验证：`render_review_docx.py` / `render_review_md.py` 仅用作 NRS_ROOT 探测，**不打开**文件），所以发布版瘦身 92%（150 MB → 11 MB）
- **manifest.tsv 不再随发布版带**（325 KB）。同样只被 `run_pipeline.py` 写、不被运行时读
- **`test_no_identifiers.py` 升级**：找不到 cases.jsonl 时打印 skip 并以 0 退出，而不是 fail
- **`extract_concerns.py` 全面重写**：
  - 16 原始 axis → 12 references axis 的**显式映射**（`raw_to_canonical` 字段）
  - severity 三档（major / minor / minor-major）从评论文本关键词密度推断
  - method family 从**全文**（不是只 `corresponding` 字段）扫描，**unspecified 从 1287 降到 20**
  - 输出含 `raw_to_canonical` 与 `method_keywords` 元数据，方便复核
- **README 重大更新**：实测频次表替换占位描述，包括：
  - 12 axis 的 1287 PRF 命中次数（`experimental-design` 6776 排第一）
  - 9 个方法家族实测 case 数（`review-theory` 1177 排第一，符合 Nature 真实分布）
  - severity 三档分布解释

### 数据规模

- 1287 cases 蒸馏元数据全部归到 4 个小 JSON：
  - `index_axes.json` (1.8 KB) —— 12 axis 频次 + 映射
  - `index_methods.json` (636 B) —— 9 方法家族
  - `index_severity.json` (1.1 KB) —— 12 axis × 3 档
  - `snap_full_v1.2.json` (306 B) —— 封版 SHA256
- cases.jsonl 移到工作区 `nature_open_peer_review/build/snapshots/snap_full/`，保留作为离线语料

### 已知问题

- severity 分类里"minor 占 80%+"反映了真实 PRF 的措辞倾向（reviewer 普遍礼貌），不是 axis 偏差。如需调权重可改 `extract_concerns.py` 的 SEV_KEYWORDS
- 装机脚本生成的 `.nrs_root` 指向 release 目录，与 install.ps1 的 `-ReleaseRoot` 参数共用
