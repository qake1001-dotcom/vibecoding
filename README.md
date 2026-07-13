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

`ash
pip install -r requirements.txt
`

### 2. 启动应用

`ash
streamlit run app.py
`

浏览器自动打开 http://localhost:8501

### 3. 首次登录

- 用户名: admin
- 密码: admin123

## 功能模块

| 模块 | 说明 | 状态 |
|------|------|------|
| 首页 | 系统概览、快捷入口 | ✅ |
| 学生管理 | 增删改查、搜索筛选 | ✅ |
| 成绩管理 | 录入、查询、修改 | ✅ |
| 统计分析 | 图表展示、数据概览 | ✅ |
| 导入导出 | Excel/CSV 批量处理 | ⚠️ 部分完成 |
| 系统设置 | 班级/科目管理、数据备份 | ✅ |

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
- [ ] Phase 3: 导入导出完善
- [ ] Phase 4: 统计分析增强
- [ ] Phase 5: 测试与打包

## 许可

本项目为教育公益项目，仅供学习交流使用。

## 贡献

欢迎提交 Issue 和 Pull Request。