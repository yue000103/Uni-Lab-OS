# Modbus TCP JSON 工作流操作指南

通过 JSON 文件定义 Modbus TCP 工作流，实现对物理设备的自动化控制。无需编写 Python 代码，只需编写 JSON + CSV 即可完成设备操作。

---

## 整体流程

```
1. 准备 CSV 地址映射文件（定义设备的寄存器/线圈地址）
2. 编写 JSON 工作流文件（定义操作流程）
3. 编写 Python 启动脚本（3 行代码，加载并执行 JSON）
4. 运行
```

---

## 第 1 步：编写 CSV 地址映射文件

CSV 文件将设备的 Modbus 寄存器/线圈映射为**有意义的名称**，后续 JSON 中通过名称引用，而非裸地址。

### CSV 格式

```csv
Name,DataType,InitValue,Comment,Attribute,DeviceType,Address,
```

| 列名 | 说明 | 可选值 |
|------|------|--------|
| **Name** | 节点名称，JSON 中通过此名称引用 | 自定义英文名，如 `PUMP_START_CMD` |
| **DataType** | 数据类型 | `BOOL`, `INT16`, `FLOAT32`, `STRING` |
| **DeviceType** | Modbus 设备类型 | `coil`, `hold_register`, `input_register`, `discrete_inputs` |
| **Address** | Modbus 地址 | 整数 |
| InitValue | 初始值（可空） | - |
| Comment | 备注（可空） | - |
| Attribute | 附加属性（可空） | - |

### DeviceType 说明

| DeviceType | 含义 | 读/写 | 典型用途 |
|------------|------|-------|----------|
| `coil` | 线圈 | 读写 | 开关量控制（启动/停止、阀门开关） |
| `discrete_inputs` | 离散输入 | 只读 | 外部开关信号、传感器状态 |
| `hold_register` | 保持寄存器 | 读写 | 设定值（温度、速度、位置） |
| `input_register` | 输入寄存器 | 只读 | 实时数据（当前温度、压力） |

### 示例：my_device.csv

```csv
Name,DataType,InitValue,Comment,Attribute,DeviceType,Address,
PUMP_START_CMD,BOOL,,启动泵,,coil,8010,
PUMP_STOP_CMD,BOOL,,停止泵,,coil,8020,
PUMP_RUNNING_STATUS,BOOL,,泵运行状态反馈,,coil,8210,
MOTOR_SPEED_SET,FLOAT32,,电机速度设定,,hold_register,4000,
MOTOR_SPEED_CURRENT,FLOAT32,,电机当前速度,,hold_register,4002,
TEMP_SETPOINT,FLOAT32,,温度设定值,,hold_register,4004,
TEMP_CURRENT,FLOAT32,,当前温度读数,,input_register,4006,
VALVE_OPEN_CMD,BOOL,,开阀,,coil,8030,
VALVE_CLOSE_CMD,BOOL,,关阀,,coil,8040,
VALVE_STATUS,BOOL,,阀门状态反馈,,coil,8230,
```

### 地址注意事项

- **coil 地址转换**：CSV 中的地址会经过转换 `byteAddr = int(addr / 10)`, `bitAddr = addr % 10`, 最终地址 = `byteAddr * 8 + bitAddr`。如果你的 PLC 手册给的是字节地址，按此规则填写即可。
- **hold_register / input_register**：地址直接使用，无转换。
- **FLOAT32** 占用 2 个连续寄存器。
- **Name 不能重复**，重复的会被自动去除（保留第一条）。

---

## 第 2 步：编写 JSON 工作流文件

JSON 工作流包含三个顶层字段：

```json
{
    "register_node_list_from_csv_path": { "path": "my_device.csv" },
    "create_flow": [ ... ],
    "execute_flow": [ ... ]
}
```

| 字段 | 说明 |
|------|------|
| `register_node_list_from_csv_path` | 加载 CSV 地址映射，`path` 为 CSV 文件路径 |
| `create_flow` | 定义工作流列表（可嵌套组合） |
| `execute_flow` | 按名称指定要执行的工作流（按顺序执行） |

### 工作流的结构

每个工作流（flow）包含一个 `name` 和一组 `action`：

```json
{
    "name": "工作流名称",
    "action": [ ... ]
}
```

`action` 数组中的元素可以是：
- **ActionJson 对象**：定义一个具体操作（含 init/start/stop/cleanup 生命周期）
- **字符串**：引用另一个已定义的工作流名称（实现嵌套组合）

### ActionJson 结构

```json
{
    "address_function_to_create": [ ... ],
    "create_init_function": { ... } | null,
    "create_start_function": { ... },
    "create_stop_function": { ... } | null,
    "create_cleanup_function": { ... } | null
}
```

#### 生命周期执行顺序

```
init → start → stop → cleanup（无论成功失败都执行）
```

| 阶段 | 用途 | 可选 |
|------|------|------|
| **init** | 初始化参数（如设定速度、温度） | 是 |
| **start** | 执行主操作，等待条件满足后退出 | 否 |
| **stop** | 关闭操作（如关线圈、停电机） | 是 |
| **cleanup** | 清理工作（无论成败都会执行） | 是 |

### address_function_to_create

预先定义可复用的读写函数，供 `create_start_function` 引用：

```json
{
    "func_name": "函数名（唯一标识）",
    "node_name": "CSV中的节点Name",
    "mode": "read 或 write",
    "value": "写入的值 或 读取的数量"
}
```

### create_init_function / create_stop_function / create_cleanup_function

简单读写操作，直接指定节点和值：

```json
{
    "func_name": "函数名",
    "node_name": "CSV中的节点Name",
    "mode": "read 或 write",
    "value": "值"
}
```

### create_start_function（核心）

start 函数是最关键的部分，它执行写操作后**循环轮询条件**，直到条件满足才退出：

```json
{
    "func_name": "函数名",
    "write_functions": ["要执行的写函数名1", "写函数名2"],
    "condition_functions": ["要轮询的读函数名1", "读函数名2"],
    "stop_condition_expression": "Python 布尔表达式"
}
```

**执行逻辑：**
1. 依次调用 `write_functions` 中的写函数
2. 进入循环，不断调用 `condition_functions` 中的读函数
3. 将读取结果代入 `stop_condition_expression` 求值
4. 表达式为 `True` 时退出循环，动作完成

**`stop_condition_expression` 说明：**
- 变量名 = `condition_functions` 中的函数名
- 变量值 = 对应读函数的返回值（列表类型，用 `[0]` 取第一个元素）
- 示例：`"pump_status_read[0] and motor_stopped[0]"` 表示泵状态和电机都到位

---

## 第 3 步：完整示例

### 场景：控制一个泵启动运行，等待到位后停止

#### my_device.csv

```csv
Name,DataType,InitValue,Comment,Attribute,DeviceType,Address,
PUMP_SPEED_SET,FLOAT32,,泵速度设定,,hold_register,4000,
PUMP_START_CMD,BOOL,,启动泵,,coil,8010,
PUMP_START_STATUS,BOOL,,泵启动状态反馈,,coil,8210,
PUMP_STOP_CMD,BOOL,,停止泵,,coil,8020,
MOTOR_STOP_STATUS,BOOL,,电机停止状态反馈,,coil,8220,
```

#### my_workflow.json

```json
{
    "register_node_list_from_csv_path": {
        "path": "my_device.csv"
    },
    "create_flow": [
        {
            "name": "启动泵",
            "action": [
                {
                    "address_function_to_create": [
                        {
                            "func_name": "write_pump_start",
                            "node_name": "PUMP_START_CMD",
                            "mode": "write",
                            "value": true
                        },
                        {
                            "func_name": "read_pump_status",
                            "node_name": "PUMP_START_STATUS",
                            "mode": "read",
                            "value": 1
                        },
                        {
                            "func_name": "read_motor_status",
                            "node_name": "MOTOR_STOP_STATUS",
                            "mode": "read",
                            "value": 1
                        }
                    ],
                    "create_init_function": {
                        "func_name": "set_pump_speed",
                        "node_name": "PUMP_SPEED_SET",
                        "mode": "write",
                        "value": 50.0
                    },
                    "create_start_function": {
                        "func_name": "wait_pump_running",
                        "write_functions": ["write_pump_start"],
                        "condition_functions": ["read_pump_status", "read_motor_status"],
                        "stop_condition_expression": "read_pump_status[0] and read_motor_status[0]"
                    },
                    "create_stop_function": {
                        "func_name": "stop_pump",
                        "node_name": "PUMP_START_CMD",
                        "mode": "write",
                        "value": false
                    },
                    "create_cleanup_function": null
                }
            ]
        },
        {
            "name": "停止泵",
            "action": [
                {
                    "address_function_to_create": [
                        {
                            "func_name": "write_pump_stop",
                            "node_name": "PUMP_STOP_CMD",
                            "mode": "write",
                            "value": true
                        },
                        {
                            "func_name": "read_pump_stopped",
                            "node_name": "PUMP_START_STATUS",
                            "mode": "read",
                            "value": 1
                        }
                    ],
                    "create_init_function": null,
                    "create_start_function": {
                        "func_name": "wait_pump_stopped",
                        "write_functions": ["write_pump_stop"],
                        "condition_functions": ["read_pump_stopped"],
                        "stop_condition_expression": "not read_pump_stopped[0]"
                    },
                    "create_stop_function": {
                        "func_name": "clear_pump_stop",
                        "node_name": "PUMP_STOP_CMD",
                        "mode": "write",
                        "value": false
                    },
                    "create_cleanup_function": null
                }
            ]
        },
        {
            "name": "完整泵操作流程",
            "action": [
                "启动泵",
                "停止泵"
            ]
        }
    ],
    "execute_flow": [
        "完整泵操作流程"
    ]
}
```

### 工作流嵌套说明

上面的例子中定义了 3 个工作流：

```
"启动泵"          ← 原子操作：含 init/start/stop 生命周期
"停止泵"          ← 原子操作：含 start/stop 生命周期
"完整泵操作流程"   ← 组合操作：按顺序执行 "启动泵" → "停止泵"
```

`execute_flow` 只执行 `"完整泵操作流程"`，它会自动展开为两个子流程依次执行。

---

## 第 4 步：编写启动脚本

### run_workflow.py

```python
import json
from unilabos.device_comms.modbus_plc.client import TCPClient

# 1. 创建 Modbus TCP 客户端（改为你的设备 IP 和端口）
client = TCPClient('192.168.3.2', 502)
client._connect()

# 2. 加载并执行 JSON 工作流
with open('my_workflow.json', 'r', encoding='utf-8') as f:
    workflow = json.load(f)

client.execute_procedure_from_json(workflow)
```

如果使用 **Modbus RTU**（串口通信），将第一行改为：

```python
from unilabos.device_comms.modbus_plc.client import RTUClient
client = RTUClient(port='COM3', baudrate=9600, timeout=1)
```

### 运行

```bash
cd D:\project_python\Uni-Lab-OS_local
python run_workflow.py
```

---

## 第 5 步（可选）：本地模拟测试

如果暂时没有物理设备，可以用项目自带的 Modbus TCP 模拟服务器进行测试。

### 启动模拟服务器

需先安装 `modbus_tk`：

```bash
pip install modbus_tk
```

创建 `test_server.py`：

```python
import modbus_tk.modbus_tcp as modbus_tcp
import modbus_tk.defines as cst

server = modbus_tcp.TcpServer(address="localhost", port=5020, timeout_in_sec=1)
slave = server.add_slave(1)

# 根据你的 CSV 地址范围分配内存块
# 线圈块：从地址 800*8 开始，分配 200 个
slave.add_block('coils', cst.COILS, 800 * 8, 200)
# 保持寄存器块：从地址 4000 开始，分配 100 个
slave.add_block('holding', cst.HOLDING_REGISTERS, 4000, 100)

server.start()
print("Modbus TCP 模拟服务器运行中: localhost:5020")

try:
    while True:
        pass
except KeyboardInterrupt:
    server.stop()
```

然后将启动脚本中的地址改为 `TCPClient('localhost', 5020)` 即可测试。

---

## 附录

### A. JSON 结构速查

```
ExecuteProcedureJson
├── register_node_list_from_csv_path    ← 加载 CSV
│   └── path: "xxx.csv"
├── create_flow[]                       ← 定义工作流
│   └── WorkflowCreateJson
│       ├── name: "流程名"
│       └── action[]
│           ├── ActionJson              ← 原子操作
│           │   ├── address_function_to_create[]  ← 预定义读写函数
│           │   ├── create_init_function           ← 初始化
│           │   ├── create_start_function           ← 主执行+轮询
│           │   ├── create_stop_function            ← 停止
│           │   └── create_cleanup_function         ← 清理
│           └── "已有流程名"             ← 引用已定义的工作流
└── execute_flow[]                      ← 按名称执行
    └── "流程名"
```

### B. 支持的数据类型

| DataType | 说明 | 占用寄存器数 |
|----------|------|-------------|
| `BOOL` | 布尔值（CSV 中自动当 INT16 处理） | 1 |
| `INT16` | 16 位整数 | 1 |
| `FLOAT32` | 32 位浮点数 | 2 |
| `STRING` | 字符串 | 多个 |

### C. 相关源码位置

| 文件 | 说明 |
|------|------|
| `unilabos/device_comms/modbus_plc/client.py` | Modbus 客户端、JSON 解析、工作流引擎 |
| `unilabos/device_comms/modbus_plc/modbus.py` | Modbus 基础类（Coil, HoldRegister 等） |
| `unilabos/device_comms/modbus_plc/example_json.json` | 官方 JSON 工作流示例 |
| `unilabos/device_comms/modbus_plc/test/server.py` | Modbus TCP 模拟服务器 |
| `unilabos/device_comms/modbus_plc/test/test_workflow.py` | Python 写法的工作流示例 |
| `unilabos/devices/workstation/coin_cell_assembly/coin_cell_assembly_b.csv` | 真实设备 CSV 地址映射参考 |
