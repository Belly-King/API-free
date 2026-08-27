# API-free

一个最小可用的 **API 节点数据库 + 路由服务**，用于像 VPN 节点调度一样管理多个 API 节点，并通过统一入口调用 AI 工具接口。

## 功能

- 用 SQLite 存储 API 节点（地址、密钥、权重、启用状态）
- 统一节点管理接口：新增、查询、更新节点
- `/route` 路由接口：按节点权重优先选择可用节点，转发到目标 AI 工具 API
- 当节点配置了 `api_key` 时，会自动在转发请求时添加 `Authorization` 头

## 运行

```bash
python api_service.py
```

默认监听：`http://127.0.0.1:8080`

## API 示例

### 1) 注册节点

```bash
curl -X POST http://127.0.0.1:8080/nodes \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "node-a",
    "base_url": "https://api.example.com",
    "api_key": "your-token",
    "weight": 10,
    "enabled": true
  }'
```

### 2) 查看节点

```bash
curl http://127.0.0.1:8080/nodes
```

### 3) 通过统一路由调用 AI 接口

```bash
curl -X POST http://127.0.0.1:8080/route \
  -H 'Content-Type: application/json' \
  -d '{
    "tool_path": "/v1/chat/completions",
    "method": "POST",
    "body": {
      "model": "gpt-4o-mini",
      "messages": [{"role": "user", "content": "hello"}]
    }
  }'
```

## 测试

```bash
python -m unittest -v
```
