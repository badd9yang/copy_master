# Flames 既有协议（1.1.0）

接口：`{BASE_URL}/openapi/flames/api/v1/chat`。HTTP 对应 WS；未来若平台提供 HTTPS，则对应 WSS，验证证书及主机名。签名算法及 JSON 字段兼容旧版。

签名原文：

```text
host: {hostname}
date: {RFC1123 时间}
GET /openapi/flames/api/v1/chat HTTP/1.1
```

用 APP_SECRET 计算 HMAC-SHA256 后 Base64 编码，写入鉴权文本，再对整段 Base64 编码：

```text
hmac api_key="{APP_ID}", algorithm="hmac-sha256", headers="host date request-line", signature="{signature}"
```

平台旧协议将结果放进 authorization 查询参数，并要求 date、host、assistantCode。保留此约定，不擅自切换为未经平台确认的 Header。Base64 是编码，不是加密。不记录完整请求 URL；禁止跟随重定向。

请求 JSON：header 含 assistantCode、traceId、appId；parameter.apiCheckCode 沿用平台默认值；payload.text 为一条 role=user、content_type=text 的消息。traceId 使用随机 UUID4。

同步响应：header.code 非零为错误，只输出错误码；payload.choices.text 中 text 为正文，progress 为节点进度；无 choices 为心跳；choices.status 为 2 时结束。连接关闭、异常和超时都关闭套接字。

send/批量在写入后关闭，不等待业务确认。check/get-ip 对相同接口发起 GET，不发送业务请求。有效方括号 IP 为白名单来源，Upgrade 提示只代表到达协议升级入口，不能证明业务鉴权成功。
