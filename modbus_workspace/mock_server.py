"""
液体处理系统 Modbus TCP 模拟服务器

模拟 PLC 行为：蠕动泵/齿轮泵完成标志会在启动后延时自动置位
使用方法：python modbus_workspace/mock_server.py
"""
import threading
import time

import modbus_tk.defines as cst
import modbus_tk.modbus_tcp as modbus_tcp

HOST = "127.0.0.1"
PORT = 5020

server = modbus_tcp.TcpServer(address=HOST, port=PORT, timeout_in_sec=1)
slave = server.add_slave(1)

# 分配 Coil 地址块：覆盖 300-402
slave.add_block("coils", cst.COILS, 0, 500)
# 分配 Holding Register 地址块：覆盖 102-103
slave.add_block("holding", cst.HOLDING_REGISTERS, 0, 200)


def simulate_plc_logic():
    """模拟 PLC 逻辑：检测启动信号，延时后置位完成标志"""
    while True:
        try:
            # 蠕动泵：检测 Coil 300 (启动)，3秒后置位 Coil 310 (完成)
            pp_start = slave.get_values("coils", 300, 1)[0]
            if pp_start:
                slave.set_values("coils", 300, [False])  # 复位启动信号，防止重复触发
                print("[PLC] 蠕动泵启动，3秒后完成...")
                time.sleep(3)
                slave.set_values("coils", 310, [True])
                print("[PLC] 蠕动泵完成标志已置位")

            # 齿轮泵：检测 Coil 306 (启动)，读取时间后延时完成
            gp_start = slave.get_values("coils", 306, 1)[0]
            if gp_start:
                slave.set_values("coils", 306, [False])  # 复位启动信号，防止重复触发
                time_low = slave.get_values("holding", 102, 1)[0]
                time_high = slave.get_values("holding", 103, 1)[0]
                total_ms = time_low + (time_high << 16)
                wait_s = max(total_ms / 1000.0, 1.0)
                print(f"[PLC] 齿轮泵启动，运行 {total_ms}ms...")
                time.sleep(wait_s)
                slave.set_values("coils", 316, [True])
                slave.set_values("coils", 306, [False])
                print("[PLC] 齿轮泵完成标志已置位")

        except Exception as e:
            print(f"[PLC] 模拟逻辑异常: {e}")

        time.sleep(0.5)


server.start()
print(f"Modbus TCP 模拟服务器运行中: {HOST}:{PORT}")
print("Coil 地址范围: 0-499, Holding Register 地址范围: 0-199")
print("按 Ctrl+C 停止")

plc_thread = threading.Thread(target=simulate_plc_logic, daemon=True)
plc_thread.start()

try:
    while True:
        time.sleep(1)
except KeyboardInterrupt:
    server.stop()
    print("服务器已停止。")
