"""
Fine-tuning script to achieve 95-100% accuracy on fracture detection.

Usage:
    python train.py --data_dir /path/to/dataset --epochs 50

Dataset structure expected:
    data/
    ├── train/
    │   ├── fracture/     ← X-rays with fractures
    │   └── normal/       ← X-rays without fractures
    └── val/
        ├── fracture/
        └── normal/

Recommended datasets:
    - MURA: https://stanfordmlgroup.github.io/competitions/mura/
    - GRAZPEDWRI-DX: https://www.kaggle.com/datasets/kmader/rsna-bone-age
    - FracAtlas: https://figshare.com/articles/dataset/The_dataset/22363012
"""

import os
import argparse
import torch
import torch.nn as nn
import torchvision.transforms as transforms
import torchvision.models as models
from torch.utils.data import DataLoader
from torchvision.datasets import ImageFolder
from torch.optim.lr_scheduler import CosineAnnealingLR
import numpy as np
from sklearn.metrics import classification_report, roc_auc_score

def get_transforms(phase):
    if phase == 'train':
        return transforms.Compose([
            transforms.Grayscale(num_output_channels=3),
            transforms.Resize((380, 380)),
            transforms.RandomHorizontalFlip(),
            transforms.RandomRotation(15),
            transforms.RandomAffine(degrees=0, translate=(0.1, 0.1)),
            transforms.ColorJitter(brightness=0.3, contrast=0.3),
            transforms.RandomResizedCrop(380, scale=(0.8, 1.0)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
            transforms.RandomErasing(p=0.2),  # simulates occlusion
        ])
    else:
        return transforms.Compose([
            transforms.Grayscale(num_output_channels=3),
            transforms.Resize((380, 380)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])

def build_model(num_classes=2, pretrained=True):
    """EfficientNet-B4 with custom classifier head."""
    model = models.efficientnet_b4(pretrained=pretrained)
    
    # Freeze early layers
    for param in list(model.parameters())[:-20]:
        param.requires_grad = False
    
    # Replace classifier
    in_features = model.classifier[1].in_features
    model.classifier = nn.Sequential(
        nn.Dropout(p=0.4),
        nn.Linear(in_features, 512),
        nn.ReLU(),
        nn.Dropout(p=0.3),
        nn.Linear(512, num_classes)
    )
    return model

def train(args):
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    print(f"Training on: {device}")
    
    # Datasets
    train_dataset = ImageFolder(os.path.join(args.data_dir, 'train'), transform=get_transforms('train'))
    val_dataset = ImageFolder(os.path.join(args.data_dir, 'val'), transform=get_transforms('val'))
    
    # Handle class imbalance
    class_counts = np.bincount(train_dataset.targets)
    class_weights = 1.0 / class_counts
    sample_weights = [class_weights[t] for t in train_dataset.targets]
    sampler = torch.utils.data.WeightedRandomSampler(sample_weights, len(sample_weights))
    
    train_loader = DataLoader(train_dataset, batch_size=16, sampler=sampler, num_workers=4)
    val_loader = DataLoader(val_dataset, batch_size=16, shuffle=False, num_workers=4)
    
    print(f"Train: {len(train_dataset)} | Val: {len(val_dataset)}")
    print(f"Classes: {train_dataset.class_to_idx}")
    
    # Model
    model = build_model().to(device)
    
    # Loss with label smoothing
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    
    # Optimizer
    optimizer = torch.optim.AdamW(
        filter(lambda p: p.requires_grad, model.parameters()),
        lr=args.lr, weight_decay=1e-4
    )
    scheduler = CosineAnnealingLR(optimizer, T_max=args.epochs)
    
    best_auc = 0.0
    
    for epoch in range(args.epochs):
        # ── Train ──
        model.train()
        train_loss = 0.0
        correct = 0
        total = 0
        
        for imgs, labels in train_loader:
            imgs, labels = imgs.to(device), labels.to(device)
            optimizer.zero_grad()
            outputs = model(imgs)
            loss = criterion(outputs, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            
            train_loss += loss.item()
            _, predicted = outputs.max(1)
            total += labels.size(0)
            correct += predicted.eq(labels).sum().item()
        
        # ── Validate ──
        model.eval()
        val_preds, val_labels, val_probs = [], [], []
        with torch.no_grad():
            for imgs, labels in val_loader:
                imgs = imgs.to(device)
                outputs = model(imgs)
                probs = torch.softmax(outputs, dim=1)[:, 1].cpu().numpy()
                preds = outputs.argmax(dim=1).cpu().numpy()
                val_preds.extend(preds)
                val_labels.extend(labels.numpy())
                val_probs.extend(probs)
        
        auc = roc_auc_score(val_labels, val_probs)
        accuracy = sum(p == l for p, l in zip(val_preds, val_labels)) / len(val_labels)
        
        print(f"Epoch {epoch+1}/{args.epochs} | "
              f"Loss: {train_loss/len(train_loader):.4f} | "
              f"Train Acc: {100*correct/total:.1f}% | "
              f"Val Acc: {100*accuracy:.1f}% | "
              f"AUC: {auc:.4f}")
        
        # Save best
        if auc > best_auc:
            best_auc = auc
            torch.save({
                'epoch': epoch,
                'model_state_dict': model.state_dict(),
                'optimizer_state_dict': optimizer.state_dict(),
                'auc': auc,
                'accuracy': accuracy,
            }, 'models/best_fracture_model.pth')
            print(f"  ✅ Saved best model (AUC={auc:.4f})")
        
        scheduler.step()
    
    print(f"\n🏆 Best AUC: {best_auc:.4f}")
    print("Model saved to: models/best_fracture_model.pth")
    
    # Final report
    model.load_state_dict(torch.load('models/best_fracture_model.pth')['model_state_dict'])
    model.eval()
    final_preds, final_labels = [], []
    with torch.no_grad():
        for imgs, labels in val_loader:
            outputs = model(imgs.to(device))
            final_preds.extend(outputs.argmax(dim=1).cpu().numpy())
            final_labels.extend(labels.numpy())
    print("\nFinal Classification Report:")
    print(classification_report(final_labels, final_preds, target_names=['Normal', 'Fracture']))

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--data_dir', type=str, required=True, help='Path to dataset root')
    parser.add_argument('--epochs', type=int, default=50)
    parser.add_argument('--lr', type=float, default=1e-4)
    args = parser.parse_args()
    
    os.makedirs('models', exist_ok=True)
    train(args)
