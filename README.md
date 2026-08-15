# 轻量量化模型（A股 ETF 量化研究与策略验证系统）

1. **每日信号**：收盘后计算 10 只 ETF 的动量轮动信号，微信推送给使用者
2. **策略验证**：一套"预注册实验"机器——任何策略想法，回测 → 参数扫描 → 样本外验收。

项目现状说明：内置的动量轮动策略经过三轮预注册实验已被**证伪**（收益来自放大风险而非策略 alpha，详见 `复盘报告.md`）。本仓库因此不是"一个赚钱的策略"。

## 运行方法

环境：Python 3.11+（开发用 3.12），Windows / Linux 均可。

```bash
git clone <repo>
cd quant
python -m venv .venv
# Windows: ./.venv/Scripts/python.exe -m pip install -r requirements.txt
# Linux:   ./.venv/bin/python -m pip install -r requirements.txt

# 运行测试（应全部通过）
./.venv/Scripts/python.exe -m pytest tests/ -q
```

配置：

- `config/settings.yaml`：标的池、策略参数、回测参数、数据源选择（仓库内含示例，开箱即用）
- `config/local.yaml`：密钥文件，**不进版本库**（参考 `config/local.yaml.example`）：
  ```yaml
  tushare_token: <你的 Tushare token>
  pushplus_token: <你的 PushPlus token，用于微信推送>
  fuyao_token: <可选，同花顺金融数据 API Key>
  ```

## 使用说明

```bash
python main.py update          # 增量更新行情数据（含三层限流保护）
python main.py rebuild-wide    # 全量重建宽表缓存（标的池变更后使用）
python main.py backtest        # 回测 + 绩效报告（净值/回撤图在 report/output/）
python main.py scan            # 参数敏感性扫描（动量窗口 / 滑点）
python main.py research1b      # 预注册实验：参数集成投票（样本内选优 → 样本外验收）
python main.py research1c      # 预注册实验：慢速双动量
python main.py signal          # 每日信号：更新数据 → 校验 → 出信号 → 落盘 → 微信推送
python main.py brief           # 盘前播报（读昨日信号，不下载数据）
```

生产部署（云服务器 cron，详见 `部署手册.md`）：

```
7 9 * * 1-5  ... main.py brief     # 交易日盘前播报
37 18 * * *  ... main.py signal    # 每日收盘信号
```

## 目录结构与基本原理

```
data/      数据层：sources.py（数据源协议+注册表，支持 Tushare/东财/新浪）
           loader.py（下载，三层限流保护）、wide.py（双层存储缓存）、
           validate.py（数据校验，不过则熔断）
factors/   因子层：注册表 + 动量因子（新因子一个函数即可接入）
model/     决策层：rank.py（滞回排序）、ensemble.py（多窗口投票/调仓门控）
backtest/  回测引擎：t 日信号、t+1 开盘价成交、手续费滑点全计
report/    绩效指标、图表、参数扫描
live/      signal.py（每日信号+熔断链）、brief.py（盘前播报）、
           alert.py（日志+PushPlus 微信推送）
main.py    全部命令入口
tests/     90+ 离线测试（含引擎确定性对拍、无未来函数验证）
```

核心设计（为什么这么组织）：

- **回测与信号共用同一段决策代码**——回测里赚钱的逻辑和每天推给你的信号是同一个函数，从机制上杜绝"回测美如画、实盘两回事"
- **双层存储**：`by_code` 逐标的 parquet 是权威源（只忠实记录），宽表是派生缓存（面向计算），截面查询不扫文件
- **熔断优先**：数据下载失败、缓存过期、校验不过 → 告警并退出，绝不输出错误信号
- **预注册实验协议**：验收标准预先写死，样本内调方案、样本外只验收一次，防"调到达标为止"的过拟合

## 常见问题

**Q：策略被证伪了，这个系统每天还在跑什么？**
跑"观察信号"。动量信号作为"哪类资产近期在走强"的市场信息仍有价值，只是不配驱动自动交易。是否下单由人决定，与系统无关。

**Q：数据源挂了怎么办？**
配置里 `data_source` 一行切换（Tushare / 东财 akshare / 新浪）。复权方式不一致时系统拒绝增量更新，需走 `update --force-refetch --source X` 全量重拉流程（自动备份 + 因子连续性检查）。

**Q：如何加一个新因子？**
`factors/` 里写一个函数加 `@register("名字")`，配置里指过去即可。回测、扫描、信号自动可用。

**Q：如何换标的池？**
改 `config/settings.yaml` 的 `universe`，然后 `python main.py rebuild-wide`。标的不限于 ETF，但数据源需支持前复权（这是 ETF 数据源的硬约束，见 `复盘报告.md` 对 fuyao 的验证结论）。

**Q：复盘报告里说策略已死，那接下来呢？**
观察信号继续运行。新策略方向（均值回归 / 多因子）的立项讨论见 `复盘报告.md` 末尾和 `设计文档.md` 的两条阶梯路线图。

## 相关文档

- `复盘报告.md`：三轮预注册实验的完整证伪过程（本仓库核心阅读材料）
- `设计文档.md`：系统设计契约（v1.7，含路线图与全部关键决策）
- `部署手册.md`：云服务器部署与运维

## License

MIT
