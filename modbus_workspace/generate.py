"""
Modbus TCP 工作流代码生成器

读取 YAML 配置文件，自动生成��
  1. CSV 地址映射文件
  2. JSON 工作流文件
  3. run.py 启动脚本
  4. mock_server.py 模拟服务器

用法：python modbus_workspace/generate.py <config.yaml> [--output-dir <dir>]
"""
import argparse
import json
import os
import sys

import yaml


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def validate_config(cfg: dict):
    """校验配置完整性"""
    errors = []

    if not cfg.get("project_name"):
        errors.append("缺少 project_name")
    if not cfg.get("connection"):
        errors.append("缺少 connection 配置")
    if not cfg.get("nodes"):
        errors.append("缺少 nodes 定义")
    if not cfg.get("steps"):
        errors.append("缺少 steps 定义")
    if not cfg.get("execute"):
        errors.append("缺少 execute 入口")

    # 校验节点名唯一
    node_names = [n["name"] for n in cfg.get("nodes", [])]
    dupes = [n for n in node_names if node_names.count(n) > 1]
    if dupes:
        errors.append(f"节点名重复: {set(dupes)}")

    # 校验 steps 引用的节点存在
    node_set = set(node_names)
    for step in cfg.get("steps", []):
        action = step.get("action")
        if action in ("write", "write_register"):
            if step.get("node") not in node_set:
                errors.append(f"步骤 '{step['name']}' 引用了不存在的节点 '{step.get('node')}'")
        elif action == "write_and_poll":
            if step.get("write_node") not in node_set:
                errors.append(f"步骤 '{step['name']}' 引用了不存在的节点 '{step.get('write_node')}'")
            if step.get("poll_node") not in node_set:
                errors.append(f"步骤 '{step['name']}' 引用了不存在的节点 '{step.get('poll_node')}'")

    # 校验 procedures 引用的步骤/流程存在
    step_names = {s["name"] for s in cfg.get("steps", [])}
    proc_names = set(cfg.get("procedures", {}).keys())
    all_names = step_names | proc_names
    for proc_name, items in cfg.get("procedures", {}).items():
        for item in items:
            if item not in all_names:
                errors.append(f"流程 '{proc_name}' 引用了不存在的步骤/流程 '{item}'")

    # 校验 execute 引用存在
    for entry in cfg.get("execute", []):
        if entry not in all_names:
            errors.append(f"execute 引用了不存在的步骤/流程 '{entry}'")

    if errors:
        print("配置校验失败：")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)


# ========== CSV 生成 ==========

def generate_csv(cfg: dict) -> str:
    lines = ["Name,DataType,InitValue,Comment,Attribute,DeviceType,Address,"]
    for node in cfg["nodes"]:
        name = node["name"]
        ntype = node["type"]
        address = node["address"]
        data_type = node.get("data_type", "BOOL" if ntype == "coil" else "INT16")
        comment = node.get("comment", "")
        lines.append(f"{name},{data_type},,{comment},,{ntype},{address},")
    return "\n".join(lines) + "\n"


# ========== JSON 工作流生成 ==========

def _make_write_action(step: dict) -> dict:
    """生成 write（写入即走）的 ActionJson"""
    node = step["node"]
    value = step["value"]
    fn = f"write_{node.lower()}"
    return {
        "address_function_to_create": [
            {"func_name": fn, "node_name": node, "mode": "write", "value": value}
        ],
        "create_init_function": None,
        "create_start_function": {
            "func_name": f"do_{node.lower()}",
            "write_functions": [fn],
            "condition_functions": [],
            "stop_condition_expression": "True"
        },
        "create_stop_function": None,
        "create_cleanup_function": None
    }


def _make_write_register_action(step: dict) -> dict:
    """生成 write_register（写寄存器值）的 ActionJson"""
    # 和 write 逻辑相同，只是语义不同
    return _make_write_action(step)


def _make_write_and_poll_action(step: dict) -> dict:
    """生成 write_and_poll（写入+轮询等待）的 ActionJson"""
    w_node = step["write_node"]
    w_value = step["write_value"]
    p_node = step["poll_node"]
    reset = step.get("reset_after", False)

    w_fn = f"write_{w_node.lower()}"
    r_fn = f"read_{p_node.lower()}"

    action = {
        "address_function_to_create": [
            {"func_name": w_fn, "node_name": w_node, "mode": "write", "value": w_value},
            {"func_name": r_fn, "node_name": p_node, "mode": "read", "value": 1}
        ],
        "create_init_function": None,
        "create_start_function": {
            "func_name": f"wait_{p_node.lower()}",
            "write_functions": [w_fn],
            "condition_functions": [r_fn],
            "stop_condition_expression": f"{r_fn}[0]"
        },
        "create_stop_function": None,
        "create_cleanup_function": None
    }

    if reset:
        action["create_cleanup_function"] = {
            "func_name": f"reset_{p_node.lower()}",
            "node_name": p_node,
            "mode": "write",
            "value": False
        }

    return action


def _make_delay_action(step: dict) -> dict:
    """生成 delay（延时）的 ActionJson"""
    seconds = step["seconds"]
    return {"delay_seconds": seconds, "func_name": f"wait_{seconds}s"}


def generate_json(cfg: dict, csv_path: str) -> dict:
    conn = cfg["connection"]

    # 1. CSV 路径配置
    result = {
        "register_node_list_from_csv_path": {
            "path": csv_path,
            "skip_coil_addr_convert": conn.get("skip_coil_addr_convert", True)
        },
        "create_flow": [],
        "execute_flow": []
    }

    # 2. 生成原子步骤对应的工作流
    step_names = set()
    for step in cfg["steps"]:
        name = step["name"]
        action = step["action"]
        step_names.add(name)

        if action == "write":
            action_json = _make_write_action(step)
        elif action == "write_register":
            action_json = _make_write_register_action(step)
        elif action == "write_and_poll":
            action_json = _make_write_and_poll_action(step)
        elif action == "delay":
            action_json = _make_delay_action(step)
        else:
            print(f"未知的 action 类型: {action}")
            sys.exit(1)

        result["create_flow"].append({"name": name, "action": [action_json]})

    # 3. 生成组合流程（按定义顺序，保证先定义后引用）
    for proc_name, items in cfg.get("procedures", {}).items():
        result["create_flow"].append({"name": proc_name, "action": items})

    # 4. 执行入口
    result["execute_flow"] = cfg["execute"]

    return result


# ========== run.py 生成 ==========

def generate_run_py(cfg: dict, csv_name: str, json_name: str) -> str:
    conn = cfg["connection"]
    name = cfg["project_name"]
    return f'''"""
{name} Modbus TCP 工作流启动脚本
自动生成，请勿手动修改。修改 YAML 后重新运行 generate.py。
"""
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from unilabos.device_comms.modbus_plc.client import TCPClient

PLC_IP = "{conn['ip']}"
PLC_PORT = {conn['port']}

if "--mock" in sys.argv:
    PLC_IP = "127.0.0.1"
    PLC_PORT = 5020
    print(f"[Mock 模式] 连接 {{PLC_IP}}:{{PLC_PORT}}")

client = TCPClient(PLC_IP, PLC_PORT)
client._connect()

workflow_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "{json_name}")
with open(workflow_path, "r", encoding="utf-8") as f:
    workflow = json.load(f)

print("开始执行 {name} 流程...")
client.execute_procedure_from_json(workflow)
print("流程执行完毕。")
'''


# ========== mock_server.py 生成 ==========

def generate_mock_server(cfg: dict) -> str:
    name = cfg["project_name"]
    nodes = cfg["nodes"]

    # 计算地址范围
    coil_addrs = [n["address"] for n in nodes if n["type"] == "coil"]
    reg_addrs = [n["address"] for n in nodes if n["type"] in ("hold_register", "input_register")]

    coil_max = max(coil_addrs) + 10 if coil_addrs else 100
    reg_max = max(reg_addrs) + 10 if reg_addrs else 100

    # 生成模拟逻辑
    mock_rules = cfg.get("mock_logic", [])
    logic_lines = []
    for rule in mock_rules:
        t_node = rule["trigger_node"]
        d_node = rule["done_node"]
        delay = rule.get("delay_seconds", 3)
        t_addr = next(n["address"] for n in nodes if n["name"] == t_node)
        d_addr = next(n["address"] for n in nodes if n["name"] == d_node)
        logic_lines.append(f"""
            # {t_node} -> {d_node}
            val = slave.get_values("coils", {t_addr}, 1)[0]
            if val:
                slave.set_values("coils", {t_addr}, [False])
                print("[PLC] {t_node} 触发，{delay}秒后完成...")
                time.sleep({delay})
                slave.set_values("coils", {d_addr}, [True])
                print("[PLC] {d_node} 已置位")""")

    logic_block = "\n".join(logic_lines) if logic_lines else '            pass  # 无模拟逻辑'

    return f'''"""
{name} Modbus TCP 模拟服务器
自动生成，请勿手动修改。修改 YAML 后重新运行 generate.py。
"""
import threading
import time

import modbus_tk.defines as cst
import modbus_tk.modbus_tcp as modbus_tcp

HOST = "127.0.0.1"
PORT = 5020

server = modbus_tcp.TcpServer(address=HOST, port=PORT, timeout_in_sec=1)
slave = server.add_slave(1)

slave.add_block("coils", cst.COILS, 0, {coil_max})
slave.add_block("holding", cst.HOLDING_REGISTERS, 0, {reg_max})


def simulate_plc_logic():
    while True:
        try:
{logic_block}
        except Exception as e:
            print(f"[PLC] 模拟异常: {{e}}")
        time.sleep(0.5)


server.start()
print(f"模拟服务器运行中: {{HOST}}:{{PORT}}")
print("Coil: 0-{coil_max - 1}, Holding Register: 0-{reg_max - 1}")
print("Ctrl+C 停止")

plc_thread = threading.Thread(target=simulate_plc_logic, daemon=True)
plc_thread.start()

try:
    while True:
        time.sleep(1)
except KeyboardInterrupt:
    server.stop()
    print("已停止。")
'''


# ========== 主函数 ==========

def main():
    parser = argparse.ArgumentParser(description="Modbus TCP 工作流代码生成器")
    parser.add_argument("config", help="YAML 配置文件路径")
    parser.add_argument("--output-dir", default=None, help="输出目录（默认与配置文件同目录）")
    args = parser.parse_args()

    cfg = load_config(args.config)
    validate_config(cfg)

    name = cfg["project_name"]
    out_dir = args.output_dir or os.path.dirname(os.path.abspath(args.config))
    os.makedirs(out_dir, exist_ok=True)

    csv_name = f"{name}.csv"
    json_name = f"{name}_workflow.json"
    run_name = f"{name}_run.py"
    mock_name = f"{name}_mock_server.py"

    # 生成 CSV
    csv_content = generate_csv(cfg)
    csv_path = os.path.join(out_dir, csv_name)
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write(csv_content)
    print(f"[OK] {csv_path}")

    # 生成 JSON（CSV 路径使用相对路径）
    csv_relative = os.path.join(os.path.basename(out_dir), csv_name) if out_dir != "." else csv_name
    workflow = generate_json(cfg, csv_relative)
    json_path = os.path.join(out_dir, json_name)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(workflow, f, ensure_ascii=False, indent=4)
    print(f"[OK] {json_path}")

    # 生成 run.py
    run_content = generate_run_py(cfg, csv_name, json_name)
    run_path = os.path.join(out_dir, run_name)
    with open(run_path, "w", encoding="utf-8") as f:
        f.write(run_content)
    print(f"[OK] {run_path}")

    # 生成 mock_server.py
    mock_content = generate_mock_server(cfg)
    mock_path = os.path.join(out_dir, mock_name)
    with open(mock_path, "w", encoding="utf-8") as f:
        f.write(mock_content)
    print(f"[OK] {mock_path}")

    print(f"\n生成完毕！共 4 个文件。")
    print(f"测试：")
    print(f"  终端1: python {mock_path}")
    print(f"  终端2: python {run_path} --mock")


if __name__ == "__main__":
    main()
