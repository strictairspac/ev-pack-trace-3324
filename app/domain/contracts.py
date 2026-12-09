PROFILE = {"title": "回程车行·电池检测记录兼容推荐", "direction": "线上特征版本、并发替换和保守兜底",
    "summary": "回程二手电动车交易岗接收不同检测工位出的电池检测摘要。目录员用一致的容量状态和观测时间筛选试车候选。新格式、迟到记录和欠采样不能被误认为高置信度检测。",
    "object": "二手电动车的电池健康检测摘要和版本化容量特征",
    "outcome": "附观测年龄、来源格式及可信状态的可派试车候选",
    "workflow": ["导入电动车目录和带时间戳的实测摘要。", "把容量百分数和比率统一成整数基点。", "按过期窗口和采样数查出可用证据。",
                 "暂时退回登记复测，保留可确认的候选。", "接收新版摘要并按序列拒收迟到覆盖。", "为试车班提供稳定排序。"]}
RECORDS = [
    {"id": "EV-PEAR", "model": "Pear City", "range_km": 335, "price": 79000, "status": "listed", "odometer": 28200,
     "readings": [{"schema": 1, "sequence": 12, "captured": 120, "health_percent": "89.50", "samples": 14, "station": "south"}]},
    {"id": "EV-REED", "model": "Reed Metro", "range_km": 345, "price": 81000, "status": "listed", "odometer": 32700,
     "readings": [{"schema": 2, "sequence": 31, "captured": 130, "capacity_ratio": "0.8751", "points": 19, "station": "east"}]},
    {"id": "EV-SAND", "model": "Sand Commuter", "range_km": 340, "price": 72000, "status": "listed", "odometer": 22900,
     "readings": [{"schema": 4, "sequence": 4, "captured": 128, "capacity_guess": "0.99", "points": 99, "station": "east"}]},
    {"id": "EV-ASH", "model": "Ash City", "range_km": 350, "price": 82000, "status": "listed", "odometer": 50300,
     "readings": [{"schema": 1, "sequence": 16, "captured": 10, "health_percent": "95", "samples": 22, "station": "south"}]},
    {"id": "EV-PLUM", "model": "Plum Utility", "range_km": 580, "price": 139000, "status": "held", "odometer": 17000,
     "readings": [{"schema": 2, "sequence": 22, "captured": 150, "capacity_ratio": "0.97", "points": 20, "station": "east"}]},
]
POLICY = {"version": 1, "max_age": 90, "minimum_samples": 10, "supported": [1, 2], "keep": 6}
OTHER_POLICY = {**POLICY, "version": 2, "max_age": 75}
QUERY = {"maximum_price": 100000, "minimum_range": 250, "observed_at": 170, "minimum_health_bp": 8000}
DEMOS = [(QUERY, "EV-PEAR"), ({**QUERY, "maximum_price": 76000, "allow_review": True}, "EV-SAND"),
         ({**QUERY, "minimum_health_bp": 9800}, None), ({**QUERY, "observed_at": 121}, "EV-PEAR")]
COMMANDS = {"record_inspection": "登记时间及顺序均未倒退的新版检测摘要。",
            "hold_listing": "暂停车辆试车，保留已有检测来源。", "restore_listing": "重审检测记录后恢复试车。"}
