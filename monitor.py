#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""12306 余票提醒程序。

定时轮询指定线路的余票，命中设定日期、时段和座席时推送提醒。
配置见 config.json；运行方式见 README.md。
"""

import argparse
import json
import logging
import os
import random
import re
import sys
import time
from pathlib import Path

import requests

from notifier import Notifier

BASE = "https://kyfw.12306.cn"
INIT_URL = f"{BASE}/otn/leftTicket/init"
STATION_JS_URL = f"{BASE}/otn/resources/js/framework/station_name.js"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://kyfw.12306.cn/otn/leftTicket/init",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
}

# 控制台高亮：命中余票时打印绿色 [PASS]。
GREEN = "\033[92m"
RESET = "\033[0m"


def _enable_ansi():
    """在 Windows 控制台启用 ANSI 颜色（现代终端默认已支持）。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def print_pass(title, lines):
    """命中余票时，在控制台打印绿色 [PASS] 及明细。"""
    use_color = sys.stdout.isatty()
    if use_color:
        _enable_ansi()
        prefix, suffix = GREEN, RESET
    else:
        prefix = suffix = ""
    print(f"{prefix}[PASS]{suffix} {title}")
    for line in lines:
        print(f"{prefix}{line}{suffix}")


# 余票字符串中，车次公共字段的位置（以 "|" 分割后的下标）。
FIELD = {
    "button": 1,
    "train_code": 3,
    "from_code": 6,
    "to_code": 7,
    "start_time": 8,
    "arrive_time": 9,
    "duration": 10,
    "can_buy": 11,
    "date": 13,
}

# 各座席余票在字符串中的位置。12306 改版时优先核对这里。
SEAT_FIELDS = {
    "商务座": 32,
    "特等座": 25,
    "一等座": 31,
    "二等座": 30,
    "高级软卧": 21,
    "软卧": 23,
    "动卧": 27,
    "硬卧": 28,
    "软座": 24,
    "硬座": 29,
    "无座": 26,
}


def load_config(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def setup_logging(log_file, debug):
    logger = logging.getLogger("12306")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    logger.addHandler(stream)

    if log_file:
        try:
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setFormatter(fmt)
            logger.addHandler(file_handler)
        except OSError as exc:
            logger.warning("无法写入日志文件 %s：%s", log_file, exc)

    return logger


def has_ticket(value):
    """判断某个座席字段是否真的有票。

    仅「有」或大于 0 的数字视为有票；「无」「--」「*」以及候补等非确认
    状态都不算有票，避免误报。
    """
    if not value:
        return False
    text = str(value).strip()
    if text in ("", "无", "--", "*", "-", "－"):
        return False
    if text.isdigit():
        return int(text) > 0
    return text == "有"


class TicketClient:
    """管理 12306 会话、车站表与余票查询。"""

    def __init__(self, timeout=15, logger=None):
        self.timeout = timeout
        self.log = logger or logging.getLogger("12306")
        self.session = None
        self.query_url = None
        self.station_map = {}

    def init(self):
        """建立会话、解析动态查询接口、加载车站电报码。"""
        session = requests.Session()
        session.headers.update(HEADERS)

        resp = session.get(INIT_URL, timeout=self.timeout)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        page = resp.text

        match = re.search(r"var\s+CLeftTicketUrl\s*=\s*'([^']+)'", page)
        query_path = match.group(1) if match else "leftTicket/query"
        if not query_path.startswith("leftTicket/"):
            query_path = "leftTicket/" + query_path.lstrip("/")

        self.station_map = self._load_stations(session, page)
        self.query_url = f"{BASE}/otn/{query_path}"
        self.session = session
        self.log.info("初始化成功，查询接口：%s", self.query_url)
        return self

    def _load_stations(self, session, init_page):
        version_match = re.search(r"station_name\.js\?station_version=([0-9.]+)", init_page)
        version = version_match.group(1) if version_match else "1.9300"
        url = f"{STATION_JS_URL}?station_version={version}"
        cache = Path("stations_cache.json")

        try:
            resp = session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            resp.encoding = "utf-8"
            text = resp.text
        except requests.RequestException as exc:
            if cache.exists():
                self.log.warning("拉取车站数据失败（%s），改用本地缓存", exc)
                with open(cache, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            raise

        station_map = {}
        for item in text.split("@"):
            parts = item.split("|")
            if len(parts) >= 3 and parts[1] and parts[2]:
                station_map[parts[1]] = parts[2]

        if not station_map:
            if cache.exists():
                self.log.warning("车站数据为空，改用本地缓存")
                with open(cache, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            raise RuntimeError("车站数据解析失败，请检查网络或 12306 是否改版")

        try:
            with open(cache, "w", encoding="utf-8") as fh:
                json.dump(station_map, fh, ensure_ascii=False)
        except OSError:
            pass

        self.log.info("已加载车站数据 %d 条", len(station_map))
        return station_map

    def resolve_station(self, name):
        """中文站名 -> 电报码。先精确匹配，再尝试唯一前缀匹配。"""
        name = str(name or "").strip()
        if not name:
            return None
        if name in self.station_map:
            return self.station_map[name]

        matches = [key for key in self.station_map if key.startswith(name)]
        if len(matches) == 1:
            return self.station_map[matches[0]]
        if matches:
            self.log.warning("站名「%s」匹配到多个车站：%s，取第一个", name, "、".join(matches))
            return self.station_map[matches[0]]
        return None

    def query_route(self, from_code, to_code, train_date):
        params = {
            "leftTicketDTO.train_date": train_date,
            "leftTicketDTO.from_station": from_code,
            "leftTicketDTO.to_station": to_code,
            "purpose_codes": "ADULT",
        }
        resp = self.session.get(self.query_url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()

        if data.get("status") is False and data.get("c_url"):
            raise RuntimeError(f"接口返回 status=false，需刷新会话（c_url={data['c_url']}）")
        return data


def dump_raw(raw, logger):
    """调试用：打印一行原始字段及下标，便于 12306 改版时核对。"""
    fields = raw.split("|")
    logger.info("—— 原始字段（共 %d 项）——", len(fields))
    for index, value in enumerate(fields):
        if value:
            logger.info("  [%02d] %s", index, value)


def parse_hits(data, from_name, to_name, time_start, time_end, seat_types, logger, debug=False):
    """从接口响应中筛出时段内且有票的车次，返回可读文本列表。"""
    payload = data.get("data") or {}
    result = payload.get("result") or []

    if debug and result:
        dump_raw(result[0], logger)

    hits = []
    for raw in result:
        fields = raw.split("|")
        if len(fields) < 33:
            continue

        if "停运" in (fields[FIELD["button"]] or ""):
            continue

        start_time = fields[FIELD["start_time"]]
        if not start_time or not (time_start <= start_time <= time_end):
            continue

        if fields[FIELD["can_buy"]] != "Y":
            continue

        seat_texts = []
        available = False
        for name in seat_types:
            index = SEAT_FIELDS.get(name)
            if index is None:
                logger.debug("未知座席名称：%s，已跳过", name)
                continue
            value = fields[index] if index < len(fields) else ""
            seat_texts.append(f"{name}:{value or '-'}")
            if has_ticket(value):
                available = True

        if available:
            train_code = fields[FIELD["train_code"]]
            arrive_time = fields[FIELD["arrive_time"]]
            line = (
                f"{train_code} ({from_name}->{to_name}) {start_time}-{arrive_time} | "
                + " ".join(seat_texts)
            )
            hits.append(line)

    return hits


def run(config, logger, once=False, debug=False):
    notifier = Notifier(config.get("notify", {}), logger)
    client = TicketClient(timeout=config.get("timeout", 15), logger=logger).init()

    train_date = config["train_date"]

    routes = []
    for item in config.get("routes", []):
        from_name = str(item.get("from", "")).strip()
        to_name = str(item.get("to", "")).strip()
        from_code = client.resolve_station(from_name)
        to_code = client.resolve_station(to_name)
        if not from_code or not to_code:
            raise SystemExit(
                f"无法解析车站电报码：{from_name}({from_code}) -> {to_name}({to_code})，"
                "请检查 config.json 中的车站名称"
            )
        routes.append((from_name, to_name, from_code, to_code))
        logger.info("监控线路：%s(%s) -> %s(%s)", from_name, from_code, to_name, to_code)

    if not routes:
        raise SystemExit("config.json 中没有任何监控线路")

    window = config.get("time_window", {})
    time_start = window.get("start", "00:00")
    time_end = window.get("end", "23:59")
    seat_types = config.get("seat_types", ["二等座", "一等座", "无座"])

    poll = config.get("poll_interval", {})
    poll_min = float(poll.get("min", 25))
    poll_max = float(poll.get("max", 40))
    req = config.get("request_interval", {})
    req_min = float(req.get("min", 1.5))
    req_max = float(req.get("max", 3.0))
    max_failures = int(config.get("max_failures", 3))

    logger.info(
        "开始监控：日期 %s，时段 %s-%s，座席 %s，轮询 %s-%s 秒",
        train_date, time_start, time_end, "、".join(seat_types), poll_min, poll_max,
    )

    last_signature = ""
    fail_count = 0

    while True:
        now_str = time.strftime("%H:%M:%S")
        all_hits = []
        try:
            for index, (from_name, to_name, from_code, to_code) in enumerate(routes):
                data = client.query_route(from_code, to_code, train_date)
                hits = parse_hits(
                    data, from_name, to_name, time_start, time_end, seat_types, logger, debug
                )
                all_hits.extend(hits)

                if index < len(routes) - 1:
                    time.sleep(random.uniform(req_min, req_max))

            fail_count = 0
            if all_hits:
                signature = "|".join(all_hits)
                if signature != last_signature:
                    title = f"12306有票！{train_date}"
                    print_pass(title, all_hits)
                    notifier.send(title, "\n".join(all_hits))
                    last_signature = signature
                else:
                    logger.info("余票无变化，跳过重复推送")
            else:
                last_signature = ""
                logger.info("[%s] 暂无符合时段的余票，继续监控…", now_str)

        except Exception as exc:  # noqa: BLE001 - 监控循环需吞掉所有异常继续运行
            fail_count += 1
            logger.error("[%s] 查询异常(%s/%s)：%s", now_str, fail_count, max_failures, exc)
            if fail_count >= max_failures:
                logger.warning("连续失败达到阈值，尝试重建 Session 与 Cookie…")
                try:
                    client.init()
                    fail_count = 0
                except Exception as init_exc:  # noqa: BLE001
                    logger.error("重建失败：%s", init_exc)

        if once:
            break

        time.sleep(random.uniform(poll_min, poll_max))


def main():
    parser = argparse.ArgumentParser(description="12306 余票提醒程序")
    parser.add_argument("-c", "--config", default="config.json", help="配置文件路径（默认 config.json）")
    parser.add_argument("--once", action="store_true", help="只查询一轮后退出，便于测试")
    parser.add_argument("--debug", action="store_true", help="输出原始字段，便于核对接口变更")
    parser.add_argument("--test-notify", action="store_true", help="发送一条测试推送后退出")
    args = parser.parse_args()

    config_path = Path(args.config)
    if not config_path.exists():
        raise SystemExit(f"找不到配置文件：{config_path}")

    config = load_config(config_path)
    logger = setup_logging(config.get("log_file"), args.debug)

    if args.test_notify:
        Notifier(config.get("notify", {}), logger).send(
            "12306 提醒测试", "看到这条消息说明推送配置成功。"
        )
        return

    try:
        run(config, logger, once=args.once, debug=args.debug)
    except KeyboardInterrupt:
        logger.info("已手动停止")


if __name__ == "__main__":
    main()
