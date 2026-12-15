import os
import time
from ultralytics import YOLO

# 模型名称列表
model_names = ["yolo11n", "yolo11s", "yolov8n", "yolov8s"]
dataset_name = "roof_inspection_dataset"

if __name__ == "__main__":
    print("开始训练模型...")
    model_dataset_pairs = [(model_name, dataset_name) for model_name in model_names]
    
    # 训练模型
    for model_name, dataset_name in model_dataset_pairs:
        print(f"\n训练模型: {model_name} - {dataset_name}")
        model = YOLO(f"pretrained_models/{model_name}.pt")  # 加载预训练模型
        
        # 训练配置
        results = model.train(
            data=f"datasets/{dataset_name}/data.yaml",
            epochs=100,
            imgsz=640,
            name=f"{model_name}_{dataset_name}_train",
            batch=16,
            workers=4
        )
        time.sleep(2)
        
        # 导出模型
        print(f"导出模型: {model_name} - {dataset_name}")
        model.export()
        model.export(format="engine")
    
    # 使用训练后的权重进行验证
    print("\n开始验证模型...")
    for model_name, dataset_name in model_dataset_pairs:
        weight_path = f"runs/detect/{model_name}_{dataset_name}_train/weights/best.pt"
        
        # 检查权重文件是否存在
        if not os.path.exists(weight_path):
            print(f"警告: 找不到权重文件 {weight_path}，跳过验证...")
            continue
        
        print(f"\n验证: {model_name} - {dataset_name}")
        model = YOLO(weight_path)  # 加载训练好的模型
        results = model.val(
            data=f"datasets/{dataset_name}/data.yaml",
            imgsz=640,
            name=f"{model_name}_{dataset_name}_val"
        )
        print(results)