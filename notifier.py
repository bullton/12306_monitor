#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""推送模块：Bark（iOS）与企业微信群机器人，控制台输出始终可用。"""

import logging
import urllib.parse

import requests


class Notifier:
    def __init__(self, config, logger=None):
        self.cfg = config or {}
        self.log = logger or logging.getLogger("12306")

    def send(self, title, body):
        """同时向所有已启用渠道推送。"""
        self.log.info("命中提醒：%s | %s", title, body.replace("\n", " / "))
        self._send_bark(title, body)
        self._send_wecom(title, body)

    def _send_bark(self, title, body):
        cfg = self.cfg.get("bark") or {}
        if not cfg.get("enabled"):
            return

        key = str(cfg.get("key") or "").strip()
        if not key:
            self.log.warning("Bark 已启用但未填写 key，已跳过")
            return

        server = str(cfg.get("server") or "https://api.day.app").rstrip("/")
        url = (
            f"{server}/{urllib.parse.quote(key)}/"
            f"{urllib.parse.quote(title)}/{urllib.parse.quote(body)}"
        )
        params = {
            "level": cfg.get("level", "timeSensitive"),
            "sound": cfg.get("sound", "alarm"),
            "group": cfg.get("group", "12306"),
        }
        try:
            resp = requests.get(url, params=params, timeout=10)
            resp.raise_for_status()
            self.log.info("Bark 推送成功")
        except requests.RequestException as exc:
            self.log.error("Bark 推送失败：%s", exc)

    def _send_wecom(self, title, body):
        cfg = self.cfg.get("wecom") or {}
        if not cfg.get("enabled"):
            return

        webhook = str(cfg.get("webhook") or "").strip()
        if not webhook:
            self.log.warning("企业微信已启用但未填写 webhook，已跳过")
            return

        payload = {"msgtype": "text", "text": {"content": f"{title}\n{body}"}}
        try:
            resp = requests.post(webhook, json=payload, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if data.get("errcode", 0) != 0:
                self.log.error("企业微信推送失败：%s", data)
            else:
                self.log.info("企业微信推送成功")
        except (requests.RequestException, ValueError) as exc:
            self.log.error("企业微信推送失败：%s", exc)
