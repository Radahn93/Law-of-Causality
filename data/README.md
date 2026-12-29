# Measurements / 实测数据

NUC8i5BEK, EC 03.19, 2026-12-28.

| File | Kext | Content / 内容 |
|---|---|---|
| `smc-log-20261228.csv` | – | speed and temperatures before the kext existed / 还没有 kext 时的转速和温度 |
| `p0-*.csv` | 0.1.0 | read-only record; `sim_duty` was computed with 1 % per 2 s / 只读记录；`sim_duty` 按每 2 秒 1% 计算 |
| `p1-*` | 0.2.0 | first write, 35 → 50 % for 30 s / 第一次写入 |
| `p2-20261228-205810.*` | 0.3.0 | calibration / 校准 |
| `p2-heat-*.csv` | 0.3.0 | 35 % held under full load / 固定 35% 时满载 |
| `p3-20261228-213848.*` | 0.4.0 | SMC keys, `smctest.py` / SMC 键测试 |
| `p3-fanbar-*.csv` | 0.4.0 | FanBar running a curve / FanBar 按曲线控速 |
