# 学生信息管理系统 (SIMS)

> 为偏远地区和农村学校打造的轻量级学生信息管理工具。

## 项目简介

本项目旨在解决偏远地区及农村学校学生信息管理混乱、效率低下的问题。
系统提供学生信息管理、成绩录入、数据统计分析、数据导入导出等功能，
界面简洁直观，无需服务器即可运行。

## 技术栈

- **语言**: Python 3.11+
- **GUI 框架**: Streamlit 1.56+
- **数据库**: SQLite3（内置，零配置）
- **数据处理**: pandas
- **可视化**: pyecharts + plotly + matplotlib
- **打包发布**: PyInstaller

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 启动应用

```powershell
$env:ADMIN_PASSWORD = "请设置至少12位的高强度初始密码"
streamlit run app.py
```

浏览器自动打开 http://localhost:8501

### 3. 首次登录

- 默认用户名为 `admin`，可通过 `ADMIN_USERNAME` 环境变量修改。
- 首次启动前必须通过 `ADMIN_PASSWORD` 设置至少 12 位的高强度初始密码。
- 系统不会显示、生成或保存明文默认密码。

Windows 单文件部署、升级与回退见 [部署手册](docs/部署手册.md)。日常操作见
[用户操作手册](docs/用户操作手册.md)，备份与故障恢复见 [备份恢复手册](docs/备份恢复手册.md)。

## 功能模块

| 模块 | 说明 | 状态 |
|------|------|------|
| 首页 | 系统概览、快捷入口 | ✅ |
| 学生管理 | 增删改查、搜索筛选 | ✅ |
| 成绩管理 | 录入、查询、修改 | ✅ |
| 统计分析 | 图表展示、数据概览 | ✅ |
| 导入导出 | Excel/CSV 事务导入，Excel/CSV/PDF 导出 | ✅ |
| 系统设置 | 班级/科目管理、数据备份 | ✅ |
| 校园卡管理 | 首次发卡、挂失冻结、补卡注销、虚拟安全卡 | ✅ |
| 门禁管理 | 区域时段、设备身份、通行授权、离线快照和事件补传 | ✅ |
| 资金账务 | 钱包、三渠道沙箱、退款复核、调账销户和自动对账 | ✅ |
| 离线消费终端 | 签名额度、断网消费、撤权同步、幂等补传和清算 | ✅ |

## 目录结构

`
学生信息管理/
├── app.py                    # 入口文件
├── config.py                 # 全局配置
├── requirements.txt          # 依赖清单
├── README.md                 # 项目说明
├── core/                     # 核心业务层
├── models/                   # 数据模型层
├── utils/                    # 工具层
├── pages/                    # Streamlit 页面
├── assets/                   # 静态资源
├── data/                     # 运行时数据
├── tests/                    # 测试
└── docs/                     # 文档
`

## 运行环境

- Windows 7/10/11（推荐）
- macOS / Linux 也可运行
- 内存 >= 2GB
- 硬盘 >= 500MB

## 开发计划

- [x] Phase 1: 基础搭建
- [x] Phase 2: 核心功能
- [x] Phase 3: 导入导出完善
- [x] Phase 4: 统计分析增强
- [x] Phase 5: 测试、加密恢复与 Windows 打包
- [x] Phase 6: 校园卡身份中心
- [x] Phase 7: 门禁管理
- [x] Phase 8: 资金账务与支付沙箱
- [x] Phase 9: 离线消费与综合联调
- [ ] Phase 10: 试运行与上线

备份使用 AES-256-GCM、随机 nonce、密文与明文双 SHA-256，并要求通过环境变量提供独立的 256 位密钥。
Phase 5 验收证据见 [Phase 5 完成报告](docs/Phase5完成报告.md)和
[Phase 5 验收报告](docs/Phase5验收报告.md)。
Phase 6 和 Phase 7 验收证据见 [Phase 6 完成报告](docs/Phase6完成报告.md)和
[Phase 7 完成报告](docs/Phase7完成报告.md)。
Phase 8 资金安全与验收证据见 [Phase 8 完成报告](docs/Phase8完成报告.md)。
Phase 9 离线消费与综合联调证据见 [Phase 9 完成报告](docs/Phase9完成报告.md)。

## 许可

本项目为教育公益项目，仅供学习交流使用。

## 贡献

欢迎提交 Issue 和 Pull Request。
