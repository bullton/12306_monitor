# 12306 余票提醒程序

基于 Python 的 12306 余票监控与推送工具。定时轮询指定线路的余票，命中设定日期、时段和座席时，通过 Bark（iOS）或企业微信群机器人推送强提醒。

## 功能

- 多线路同时监控（如 珠海 / 横琴 / 珠海长隆 → 珠海机场）
- 只关注指定发车时段（默认 06:00–09:30）
- 关注指定座席（默认 二等座、一等座、无座）
- 命中后 Bark / 企业微信推送，重复票自动去重，不会反复轰炸
- 随机轮询间隔、同轮线路间隔，降低风控风险
- 查询失败自动重试，连续失败自动重建 Session / Cookie
- 车站名自动解析为电报码并本地缓存
- `--debug` 输出原始字段，12306 改版时方便核对

## 目录结构

```
config.json      配置：日期、线路、时段、座席、推送、轮询
monitor.py       主程序：会话、查询、解析、调度
notifier.py      推送：Bark + 企业微信
requirements.txt 依赖
README.md        说明
```

## 环境要求

- Python 3.9+
- 能访问 `kyfw.12306.cn`

## 安装

```bash
pip install -r requirements.txt
```

## 配置

编辑 `config.json`：

| 字段 | 说明 |
| --- | --- |
| `train_date` | 乘车日期，格式 `YYYY-MM-DD` |
| `routes` | 监控线路列表，每项 `{ "from": "出发站", "to": "到达站" }` |
| `time_window.start` / `time_window.end` | 关注发车时段，`HH:MM` |
| `seat_types` | 关注的座席名称，取值见 `monitor.py` 的 `SEAT_FIELDS` |
| `poll_interval.min` / `max` | 每轮轮询间隔（秒），随机取值 |
| `request_interval.min` / `max` | 同一轮内不同线路之间的间隔（秒） |
| `notify.bark` | Bark 推送配置 |
| `notify.wecom` | 企业微信群机器人配置 |
| `max_failures` | 连续失败多少次后重建 Session |
| `timeout` | 单次请求超时（秒） |
| `log_file` | 日志文件路径，留空则不写文件 |

### Bark 配置

1. 在 App Store 安装 Bark，打开 App 获取推送 Key。
2. 在 `config.json` 中设置：

```json
"bark": {
  "enabled": true,
  "server": "https://api.day.app",
  "key": "你的BarkKey",
  "level": "timeSensitive",
  "sound": "alarm",
  "group": "12306"
}
```

`level=timeSensitive` 可穿透 iOS 专注模式，`sound=alarm` 使用闹钟提示音。

### 企业微信配置

在群聊中添加「群机器人」，复制 Webhook 地址：

```json
"wecom": {
  "enabled": true,
  "webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..."
}
```

## 运行

```bash
python monitor.py
```

常用参数：

```bash
# 只查询一轮后退出，并打印原始字段（先验证线路、时段、解析是否正确）
python monitor.py --once --debug

# 发送一条测试推送，确认 Bark / 企业微信配置
python monitor.py --test-notify

# 使用指定配置文件
python monitor.py -c my_config.json
```

## 注意事项

- 请保持合理轮询频率（默认 25–40 秒），仅供个人出行提醒，勿用于批量抢票或商业用途。
- 12306 接口字段位置可能随改版变化。若出现「页面有票但程序没提醒」，用 `python monitor.py --once --debug` 打印原始字段，对照 `monitor.py` 的 `FIELD` 与 `SEAT_FIELDS` 调整下标即可。
- 车站名称需与 12306 站名一致（如「珠海长隆」「珠海机场」）。程序先精确匹配，再尝试唯一前缀匹配。
- 首次运行会在项目目录生成 `stations_cache.json` 并记录日志，可随时删除以强制刷新。
