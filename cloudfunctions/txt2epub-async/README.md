# txt2epub-async

异步版转换云函数，专门处理**大文件**。

## 为什么需要它

免费档的 `txt2epub` 函数被锁死在 **256MB / 3 秒**。实测 8.75MB 的 TXT 会撞满 3000ms
被杀掉（433），而 3MB 只需 2265ms。瓶颈是**执行时间**，不是包体积——包体瘦身 25.2% 后
大文件依旧失败。

SCF 的「异步执行」模式把单次执行上限从 3 秒提升到 **24 小时**（24 小时是上限，不是
实际耗时；实际耗时 = 活干完就返回）。

**关键限制**：腾讯云明确说明，异步执行开关**只能在创建函数时选择，创建后配置锁定、
不提供修改**。所以现有 `txt2epub` 函数无法改成异步，只能新建这一个。

## 它是怎么工作的

1. 客户端生成一个 32 位十六进制 `taskId`，连同正常的 `action: "convert"` 参数一起调用本函数
2. 平台立刻返回 `RequestId`（调用端不阻塞），函数在后台继续跑
3. 本函数先写一条 `{"status": "running"}` 记录，再调用**同步函数完全相同的**
   `handle_event()` 完成转换
4. 转换结束后把结果写成 `{"status": "success", "result": {...}}`（失败则
   `{"status": "failed", "error": {...}}`）

任务记录落在云存储：

```
users/{ownerId}/outputs/{taskId}.task.json
```

放在 `outputs/` 下是因为存储适配器的所有权守卫要求路径第二段必须是 `outputs`。

5. 客户端轮询**同步函数**的只读 `task_status` action 取回该记录，成功后再按
   `outputFileID` 下载 EPUB

## 与同步函数的关系

| | txt2epub（同步） | txt2epub-async（本函数） |
|---|---|---|
| 执行上限 | 3 秒（免费档锁定） | 24 小时 |
| 调用返回 | 转换结果 | RequestId（立即） |
| 转换逻辑 | `handle_event()` | **同一个 `handle_event()`** |
| 适用文件 | ≤3MB | 大文件 |

两个函数共享 `handler.py`、`core/`、`server/`，构建时由 `build_function.py` 复制，
因此转换行为不可能出现分叉。

## 构建

```bash
cd cloudfunctions/txt2epub
python build_function.py --async-function            # 完整包（含 vendor/）
python build_function.py --async-function --source-only   # 仅源码，快速校验
python build_function.py --async-function --verify-zip    # 校验 SHA256 sidecar
```

产物：`build/txt2epub-async-function.zip`

不带 `--async-function` 时行为与以前完全一致，构建同步包。

## 部署

1. 在 CloudBase 控制台**新建**函数，名称 `txt2epub-async`
2. 运行环境 Python 3.11，内存 256MB
3. **在「函数配置 → 高级设置」中勾选「异步执行」**（创建后不可再改）
4. 上传 `build/txt2epub-async-function.zip`

## 测试

```bash
set PYTHONPATH=<repo root>
python -m pytest -q tests
```
