"""
液体处理系统 Modbus TCP 工作流启动脚本

连接参数：192.168.1.99:502, Slave ID: 1
使用方法：python modbus_workspace/run.py
"""
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unilabos.device_comms.modbus_plc.client import TCPClient

# 连接参数
PLC_IP = "192.168.1.99"
PLC_PORT = 502

# 如果命令行传入 --mock，使用本地模拟服务器
if "--mock" in sys.argv:
    PLC_IP = "127.0.0.1"
    PLC_PORT = 5020
    print(f"[Mock 模式] 连接本地模拟服务器 {PLC_IP}:{PLC_PORT}")

client = TCPClient(PLC_IP, PLC_PORT)
client._connect()

workflow_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "liquid_handler_workflow.json")
with open(workflow_path, "r", encoding="utf-8") as f:
    workflow = json.load(f)

print("开始执行液体处理流程...")
client.execute_procedure_from_json(workflow)
print("流程执行完毕。")
