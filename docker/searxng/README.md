# 本地 SearXNG 渠道

零成本新闻检索渠道，替代付费搜索 API（Bocha / Tavily / Brave / SerpAPI 等）。
项目通过 `SEARXNG_BASE_URLS` 调本实例的 JSON 接口取新闻，不产生 API 费用。

## 启动 / 停止

```bash
# 启动（首次会自动拉取镜像）
docker run -d --name searxng --restart unless-stopped -p 8080:8080 \
  -v "$PWD/docker/searxng/settings.yml:/etc/searxng/settings.yml:ro" \
  -e SEARXNG_BASE_URL=http://localhost:8080/ \
  -e SEARXNG_SECRET="$(openssl rand -hex 32)" \
  searxng/searxng:latest

# 停止 / 删除
docker stop searxng
docker rm -f searxng
```

项目侧配置（`.env`）：

```bash
SEARXNG_BASE_URLS=http://127.0.0.1:8080
```

改完 `.env` 需重启 Web 服务生效。

## 自检

```bash
curl -sS "http://127.0.0.1:8080/search?q=%E8%B4%B5%E5%B7%9E%E8%8C%85%E5%8F%B0&format=json" | head -c 300
```

返回 JSON 且带 `results` 即正常；`{"error": ...}` 或空 `results` 说明引擎全被限流。

## settings.yml 里需要注意的两点

- `search.formats` 必须包含 `json`，否则项目调用会拿到 HTML。
- `server.secret_key` 故意写成占位值，真实值由启动参数 `SEARXNG_SECRET` 注入，仓库里不落密钥。
- `outgoing.proxies` 走宿主机 Clash（`host.docker.internal:7897`）。若本机没有该端口代理，删掉这一段，容器会直连；国内网络下 google / duckduckgo 可能不可用，此时只剩 360、baidu 可用。

## 已知限制

- 聚合的是通用网页结果，多数引擎不返回发布日期，项目侧靠标题/摘要里的日期文本兜底推断；缺少日期的条目在「最新消息」等严格时效维度会被丢弃或保留（视渠道能力标记）。
- 中文财经源质量一般，会出现行情页、百科页混入。需要更强的时效性时，再叠加一个带 Key 的付费渠道（Bocha / Tavily）。
- 依赖 Docker Desktop 常驻，重启机器后需确认容器状态：`docker ps --filter name=searxng`。
