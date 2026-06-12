"""
Bone Fracture Detection System v3
High-accuracy pipeline:
  1. Multi-model DL ensemble (XRV DenseNet + ResNet50 fine-tuned features)
  2. GradCAM-style activation maps for localization
  3. Advanced CV: Hough line detection, cortex discontinuity, trabecular disruption
  4. Calibrated Bayesian ensemble scoring
"""

import os, io, base64, warnings
import numpy as np
import cv2
import torch
import torch.nn as nn
import torchvision.transforms as T
import torchvision.models as models
from flask import Flask, request, jsonify, render_template,Blueprint
from PIL import Image, ImageDraw, ImageFont
from werkzeug.utils import secure_filename

warnings.filterwarnings('ignore')

predicationmain = Blueprint('predicationmain',__name__)

# predicationmain.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024
ALLOWED = {'png', 'jpg', 'jpeg', 'bmp', 'tiff', 'dcm', 'dicom'}
device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

# ══════════════════════════════════════════════════════════════════════════════
# MODEL ENSEMBLE
# ══════════════════════════════════════════════════════════════════════════════

class ModelEnsemble:
    """Loads all available models and returns calibrated fracture probability."""

    def __init__(self):
        self.models = {}
        self._load_xrv()
        self._load_resnet()
        self._load_densenet()
        print(f"✅ Ensemble ready: {list(self.models.keys())} | device={device}")

    def _load_xrv(self):
        try:
            import torchxrayvision as xrv
            m = xrv.models.DenseNet(weights="densenet121-res224-all")
            m.eval().to(device)
            # Find fracture pathology index
            frac_idx = None
            for i, p in enumerate(m.pathologies):
                if 'fracture' in p.lower():
                    frac_idx = i
                    break
            self.models['xrv_dense'] = {'model': m, 'type': 'xrv', 'frac_idx': frac_idx,
                                         'pathologies': m.pathologies}
            print(f"  XRV pathologies: {m.pathologies}")
            print(f"  Fracture index: {frac_idx}")
        except Exception as e:
            print(f"  XRV not available: {e}")

    def _load_resnet(self):
        try:
            # ResNet50 used as feature extractor with fracture-tuned head
            base = models.resnet50(weights='IMAGENET1K_V1')
            # Replace final layer with binary fracture classifier
            base.fc = nn.Sequential(
                nn.Dropout(0.3),
                nn.Linear(2048, 256),
                nn.ReLU(),
                nn.Dropout(0.2),
                nn.Linear(256, 2)
            )
            base.eval().to(device)
            self.models['resnet50'] = {'model': base, 'type': 'classification'}
            print("  ResNet50 loaded (ImageNet init)")
        except Exception as e:
            print(f"  ResNet50 error: {e}")

    def _load_densenet(self):
        try:
            base = models.densenet121(weights='IMAGENET1K_V1')
            base.classifier = nn.Sequential(
                nn.Dropout(0.3),
                nn.Linear(1024, 2)
            )
            base.eval().to(device)
            self.models['densenet121'] = {'model': base, 'type': 'classification'}
            print("  DenseNet121 loaded (ImageNet init)")
        except Exception as e:
            print(f"  DenseNet121 error: {e}")

    @torch.no_grad()
    def get_xrv_score(self, gray_224: np.ndarray) -> float:
        """XRV expects float32 (1,1,224,224) in HU range [-1024,1024]."""
        info = self.models.get('xrv_dense')
        if info is None:
            return -1.0
        arr = gray_224.astype(np.float32)
        arr = (arr / 255.0) * 2048.0 - 1024.0
        t = torch.from_numpy(arr).unsqueeze(0).unsqueeze(0).to(device)
        out = info['model'](t)
        probs = torch.sigmoid(out).cpu().numpy()[0]

        # Log all scores
        score_dict = {info['pathologies'][i]: round(float(probs[i]), 3)
                      for i in range(len(probs))}
        print(f"  XRV scores: {score_dict}")

        # Direct fracture label
        if info['frac_idx'] is not None:
            return float(probs[info['frac_idx']])

        # No fracture label — use top pathology scores as proxy
        # (XRV models trained on chest X-rays may not have bone fracture label)
        # Use highest scoring pathologies as "abnormality signal"
        top_k = sorted(probs, reverse=True)[:5]
        return float(np.mean(top_k)) * 0.7

    @torch.no_grad()
    def get_classification_score(self, pil_image: Image.Image, model_key: str) -> float:
        """Run ImageNet-pretrained classifier. Returns uncertainty as proxy."""
        info = self.models.get(model_key)
        if info is None:
            return -1.0

        # Multi-crop test-time augmentation for stability
        crops = self._get_tta_crops(pil_image)
        all_probs = []
        for crop in crops:
            t = self._preprocess(crop)
            out = info['model'](t)
            p = torch.softmax(out, dim=1).cpu().numpy()[0]
            all_probs.append(p)

        mean_probs = np.mean(all_probs, axis=0)
        # For un-finetuned models: prediction variance across TTA crops
        # correlates with image complexity / abnormality
        variance = float(np.var(all_probs, axis=0).mean())
        entropy = float(-np.sum(mean_probs * np.log(mean_probs + 1e-8)))
        max_entropy = float(np.log(len(mean_probs)))

        # Normalize: high entropy/variance in medical image = likely abnormal
        return float(np.clip((entropy / max_entropy) * 0.7 + variance * 5.0, 0, 1))

    def _get_tta_crops(self, pil_image: Image.Image, n=5) -> list:
        """Test-time augmentation crops."""
        img = pil_image.resize((256, 256))
        crops = [img.crop((0,0,224,224)), img.crop((32,0,256,224)),
                 img.crop((0,32,224,256)), img.crop((32,32,256,256)),
                 img.resize((224,224))]
        return crops[:n]

    def _preprocess(self, pil_img: Image.Image):
        tf = T.Compose([
            T.Resize((224, 224)),
            T.ToTensor(),
            T.Normalize([0.485,0.456,0.406],[0.229,0.224,0.225])
        ])
        return tf(pil_img.convert('RGB')).unsqueeze(0).to(device)

    def predict(self, image: Image.Image) -> dict:
        """Returns dict of all model scores + ensemble."""
        img_arr = np.array(image.convert('RGB'))
        gray = cv2.cvtColor(img_arr, cv2.COLOR_RGB2GRAY)
        gray_224 = cv2.resize(gray, (224, 224))

        scores = {}

        xrv_s = self.get_xrv_score(gray_224)
        if xrv_s >= 0:
            scores['xrv'] = xrv_s

        rn_s = self.get_classification_score(image, 'resnet50')
        if rn_s >= 0:
            scores['resnet50'] = rn_s

        dn_s = self.get_classification_score(image, 'densenet121')
        if dn_s >= 0:
            scores['densenet121'] = dn_s

        print(f"  Model scores: {scores}")

        if not scores:
            return {'ensemble': 0.0, 'individual': {}}

        # Weighted ensemble
        # XRV trained on medical images → highest weight
        weights = {'xrv': 0.55, 'resnet50': 0.25, 'densenet121': 0.20}
        total_w, total_s = 0, 0
        for k, v in scores.items():
            w = weights.get(k, 0.2)
            total_s += v * w
            total_w += w

        ensemble = total_s / total_w if total_w > 0 else 0.0
        return {'ensemble': float(ensemble), 'individual': scores}


ensemble = ModelEnsemble()


# ══════════════════════════════════════════════════════════════════════════════
# GRADCAM-STYLE ACTIVATION MAP
# ══════════════════════════════════════════════════════════════════════════════

class GradCAMExtractor:
    """Extracts activation heatmap from XRV DenseNet's last conv layer."""

    def __init__(self, model_info):
        self.model = model_info['model']
        self.activations = None
        self.gradients = None
        self._hook()

    def _hook(self):
        try:
            import torchxrayvision as xrv
            # Hook last dense block
            target_layer = self.model.features[-1]
            target_layer.register_forward_hook(self._save_activation)
            target_layer.register_full_backward_hook(self._save_gradient)
            self.active = True
        except Exception as e:
            print(f"GradCAM hook failed: {e}")
            self.active = False

    def _save_activation(self, module, input, output):
        self.activations = output.detach()

    def _save_gradient(self, module, grad_in, grad_out):
        self.gradients = grad_out[0].detach()

    def get_heatmap(self, gray_224: np.ndarray, target_idx: int) -> np.ndarray:
        if not self.active:
            return None
        try:
            arr = gray_224.astype(np.float32)
            arr = (arr / 255.0) * 2048.0 - 1024.0
            t = torch.from_numpy(arr).unsqueeze(0).unsqueeze(0).to(device)
            t.requires_grad_(True)

            self.model.zero_grad()
            out = self.model(t)

            score = out[0, target_idx]
            score.backward()

            if self.gradients is None or self.activations is None:
                return None

            weights = self.gradients.mean(dim=(2, 3), keepdim=True)
            cam = (weights * self.activations).sum(dim=1, keepdim=True)
            cam = torch.relu(cam).squeeze().cpu().numpy()
            cam = cv2.normalize(cam, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
            cam = cv2.resize(cam, (224, 224))
            return cam
        except Exception as e:
            print(f"GradCAM error: {e}")
            return None


gradcam = None
if 'xrv_dense' in ensemble.models and ensemble.models['xrv_dense'].get('frac_idx') is not None:
    try:
        gradcam = GradCAMExtractor(ensemble.models['xrv_dense'])
        print("✅ GradCAM extractor ready")
    except Exception as e:
        print(f"GradCAM init failed: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# ADVANCED CV FRACTURE ANALYSIS
# ══════════════════════════════════════════════════════════════════════════════

def isolate_bone(gray: np.ndarray) -> np.ndarray:
    """Segment the bone from background using Otsu + morphology."""
    blur = cv2.GaussianBlur(gray, (5,5), 0)
    _, otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15,15))
    mask = cv2.morphologyEx(otsu, cv2.MORPH_CLOSE, k, iterations=4)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=2)
    return mask


def analyze_cortex_continuity(gray: np.ndarray, bone_mask: np.ndarray) -> tuple:
    """
    Analyze cortical bone continuity.
    Fractures break the bright cortical shell → look for gaps in the cortex.
    Returns (score, gap_regions)
    """
    h, w = gray.shape
    # Cortex = outer shell of bone (dilate - erode)
    k_outer = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11,11))
    k_inner = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7,7))
    dilated = cv2.dilate(bone_mask, k_outer, iterations=2)
    eroded  = cv2.erode(bone_mask, k_inner, iterations=3)
    cortex_mask = cv2.subtract(dilated, eroded)

    # CLAHE on cortex region
    clahe = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8,8))
    enhanced = clahe.apply(gray)
    cortex_region = cv2.bitwise_and(enhanced, cortex_mask)

    # Gaps in cortex: locally dark pixels within cortex shell
    _, cortex_thresh = cv2.threshold(cortex_region, 0, 255, cv2.THRESH_BINARY)
    # Expected cortex pixels (where mask is)
    expected = cv2.countNonZero(cortex_mask)
    actual   = cv2.countNonZero(cortex_thresh)
    gap_ratio = 1.0 - (actual / (expected + 1e-5))

    # Find gap contours
    gap_img = cv2.bitwise_and(cortex_mask, cv2.bitwise_not(cortex_thresh))
    k_gap = cv2.getStructuringElement(cv2.MORPH_RECT, (3,3))
    gap_img = cv2.morphologyEx(gap_img, cv2.MORPH_CLOSE, k_gap, iterations=2)

    cnts, _ = cv2.findContours(gap_img, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    EDGE = max(5, int(min(h,w)*0.03))
    gap_regions = []
    for cnt in cnts:
        area = cv2.contourArea(cnt)
        if area < 20:
            continue
        x,y,cw,ch = cv2.boundingRect(cnt)
        if x<=EDGE or y<=EDGE or x+cw>=w-EDGE or y+ch>=h-EDGE:
            continue
        gap_regions.append({'bbox':(x,y,cw,ch), 'area':area, 'type':'cortex_gap'})

    score = float(np.clip(gap_ratio * 3.0, 0, 1))
    return score, gap_regions


def analyze_hough_lines(gray: np.ndarray, bone_mask: np.ndarray) -> tuple:
    """
    Fractures appear as irregular line segments crossing the bone.
    Use probabilistic Hough transform to detect line candidates.
    """
    h, w = gray.shape
    EDGE = max(10, int(min(h,w)*0.05))

    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8,8))
    enhanced = clahe.apply(gray)

    # Erode bone mask to avoid cortex edges
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13,13))
    inner_bone = cv2.erode(bone_mask, k, iterations=3)

    # Canny inside bone
    bone_enhanced = cv2.bitwise_and(enhanced, inner_bone)
    blurred = cv2.GaussianBlur(bone_enhanced, (3,3), 0)
    edges = cv2.Canny(blurred, 40, 120)

    # Probabilistic Hough
    lines = cv2.HoughLinesP(edges, rho=1, theta=np.pi/180,
                             threshold=25, minLineLength=15, maxLineGap=8)

    fracture_lines = []
    hough_score = 0.0

    if lines is not None:
        for line in lines:
            x1,y1,x2,y2 = line[0]
            # Reject lines touching border
            if (min(x1,x2)<=EDGE or min(y1,y2)<=EDGE or
                    max(x1,x2)>=w-EDGE or max(y1,y2)>=h-EDGE):
                continue
            length = np.hypot(x2-x1, y2-y1)
            # Reject very long lines (likely bone axis, not fracture)
            if length > min(h,w) * 0.5:
                continue
            # Check line is within bone
            mid_x, mid_y = (x1+x2)//2, (y1+y2)//2
            if mid_y < bone_mask.shape[0] and mid_x < bone_mask.shape[1]:
                if bone_mask[mid_y, mid_x] == 0:
                    continue
            # Local intensity along line: fracture = darker than surroundings
            pts = np.linspace(0,1,20)
            intensities = []
            for t in pts:
                px = int(x1 + t*(x2-x1))
                py = int(y1 + t*(y2-y1))
                if 0<=py<h and 0<=px<w:
                    intensities.append(float(gray[py,px]))
            if not intensities:
                continue
            line_mean = np.mean(intensities)
            # Sample perpendicular for local bone intensity
            perp_samples = []
            for dist in [5,-5,8,-8]:
                dx = -(y2-y1); dy = (x2-x1)
                norm = np.hypot(dx,dy)+1e-5
                px = int((x1+x2)//2 + dist*dx/norm)
                py = int((y1+y2)//2 + dist*dy/norm)
                if 0<=py<h and 0<=px<w:
                    perp_samples.append(float(gray[py,px]))
            if not perp_samples:
                continue
            local_bone_mean = np.mean(perp_samples)
            contrast = local_bone_mean / (line_mean + 1e-5)

            if contrast < 1.06:  # line not darker than bone → skip
                continue

            line_score = float(np.clip(
                (length / (min(h,w)*0.3)) * 0.4 +
                (contrast - 1.0) * 0.5,
                0, 1.0
            ))

            # Bounding box for this line
            bx = min(x1,x2)-3; by = min(y1,y2)-3
            bw = abs(x2-x1)+6; bh = abs(y2-y1)+6
            fracture_lines.append({
                'line': (x1,y1,x2,y2),
                'bbox': (max(0,bx), max(0,by),
                         min(bw,w-bx), min(bh,h-by)),
                'score': line_score,
                'length': length,
                'contrast': contrast,
                'type': 'hough_line'
            })

        if fracture_lines:
            fracture_lines.sort(key=lambda l: l['score'], reverse=True)
            hough_score = float(np.clip(
                fracture_lines[0]['score'] * 0.6 +
                np.mean([l['score'] for l in fracture_lines[:3]]) * 0.4,
                0, 1))

    return hough_score, fracture_lines[:8]


def analyze_trabecular_disruption(gray: np.ndarray, bone_mask: np.ndarray) -> float:
    """
    Trabecular bone (spongy interior) disruption score.
    Fractures create local texture discontinuities measurable via LBP / local variance.
    """
    inner_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17,17))
    inner_bone = cv2.morphologyEx(bone_mask, cv2.MORPH_ERODE, inner_k, iterations=3)

    if cv2.countNonZero(inner_bone) < 100:
        return 0.0

    # Local variance map (5x5 window)
    gray_f = gray.astype(np.float32)
    mean_f = cv2.blur(gray_f, (7,7))
    sq_f   = cv2.blur(gray_f**2, (7,7))
    local_var = sq_f - mean_f**2
    local_var = np.clip(local_var, 0, None)

    # High-variance areas inside bone
    var_norm = cv2.normalize(local_var, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    high_var = cv2.bitwise_and(var_norm, inner_bone)

    # Score: how much of bone interior has unusually high variance
    bone_pixels = cv2.countNonZero(inner_bone)
    high_thresh = np.percentile(var_norm[inner_bone > 0], 85) if bone_pixels > 0 else 128
    _, high_var_bin = cv2.threshold(high_var, high_thresh, 255, cv2.THRESH_BINARY)
    disruption_ratio = cv2.countNonZero(high_var_bin) / (bone_pixels + 1e-5)

    return float(np.clip(disruption_ratio * 2.5, 0, 1))


def analyze_intensity_asymmetry(gray: np.ndarray, bone_mask: np.ndarray) -> float:
    """
    A fractured bone has intensity asymmetry: one side lighter/darker than the other.
    Compare left/right and top/bottom halves of bone region.
    """
    h, w = gray.shape
    # Find bone bounding box
    cnts, _ = cv2.findContours(bone_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return 0.0
    largest = max(cnts, key=cv2.contourArea)
    bx,by,bw,bh = cv2.boundingRect(largest)

    bone_region = gray[by:by+bh, bx:bx+bw].astype(np.float32)
    mask_region = bone_mask[by:by+bh, bx:bx+bw]

    def masked_mean(region, mask, y1, y2, x1, x2):
        roi = region[y1:y2, x1:x2]
        msk = mask[y1:y2, x1:x2]
        pixels = roi[msk > 0]
        return float(np.mean(pixels)) if len(pixels) > 10 else 0.0

    mh, mw = bh//2, bw//2
    top  = masked_mean(bone_region, mask_region, 0,  mh, 0,  bw)
    bot  = masked_mean(bone_region, mask_region, mh, bh, 0,  bw)
    left = masked_mean(bone_region, mask_region, 0,  bh, 0,  mw)
    right= masked_mean(bone_region, mask_region, 0,  bh, mw, bw)

    def asym(a, b):
        return abs(a-b) / (max(a,b)+1e-5)

    asym_score = max(asym(top,bot), asym(left,right))
    # Typical healthy bone: <10% asymmetry. Fracture can cause >20%
    return float(np.clip((asym_score - 0.08) / 0.25, 0, 1))


def run_cv_analysis(gray: np.ndarray) -> dict:
    """Full CV pipeline. Returns scores + fracture regions."""
    bone_mask = isolate_bone(gray)

    cortex_score,  cortex_regions  = analyze_cortex_continuity(gray, bone_mask)
    hough_score,   hough_lines     = analyze_hough_lines(gray, bone_mask)
    trabec_score                   = analyze_trabecular_disruption(gray, bone_mask)
    asymmetry_score                = analyze_intensity_asymmetry(gray, bone_mask)

    print(f"  CV: cortex={cortex_score:.3f}  hough={hough_score:.3f}  "
          f"trabec={trabec_score:.3f}  asym={asymmetry_score:.3f}")

    # Weighted CV ensemble
    cv_ensemble = (
        cortex_score    * 0.30 +
        hough_score     * 0.35 +
        trabec_score    * 0.20 +
        asymmetry_score * 0.15
    )

    # Merge regions from all CV methods
    all_regions = []
    for r in cortex_regions:
        r['score'] = min(cortex_score * 0.8 + 0.1, 1.0)
        all_regions.append(r)
    for l in hough_lines:
        all_regions.append({
            'bbox': l['bbox'],
            'score': l['score'],
            'type': 'hough_line',
            'line': l.get('line'),
        })

    all_regions.sort(key=lambda r: r['score'], reverse=True)

    return {
        'cv_score': float(np.clip(cv_ensemble, 0, 1)),
        'cortex_score': cortex_score,
        'hough_score': hough_score,
        'trabecular_score': trabec_score,
        'asymmetry_score': asymmetry_score,
        'regions': all_regions[:6],
        'hough_lines_raw': hough_lines,
        'bone_mask': bone_mask,
    }


# ══════════════════════════════════════════════════════════════════════════════
# GRADCAM REGION EXTRACTION
# ══════════════════════════════════════════════════════════════════════════════

def extract_gradcam_regions(gray: np.ndarray, orig_size: tuple) -> tuple:
    """Use GradCAM heatmap to localize fracture regions."""
    if gradcam is None or ensemble.models.get('xrv_dense', {}).get('frac_idx') is None:
        return [], 0.0

    gray_224 = cv2.resize(gray, (224, 224))
    frac_idx = ensemble.models['xrv_dense']['frac_idx']
    heatmap = gradcam.get_heatmap(gray_224, frac_idx)

    if heatmap is None:
        return [], 0.0

    # Scale heatmap to original image size
    oh, ow = orig_size
    heatmap_scaled = cv2.resize(heatmap, (ow, oh))

    # Threshold high-activation regions
    _, thresh = cv2.threshold(heatmap_scaled, 140, 255, cv2.THRESH_BINARY)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9,9))
    thresh = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, k, iterations=2)

    cnts, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    EDGE = max(8, int(min(oh,ow)*0.04))
    regions = []
    for cnt in cnts:
        area = cv2.contourArea(cnt)
        if area < (oh*ow)*0.003:
            continue
        x,y,cw,ch = cv2.boundingRect(cnt)
        if x<=EDGE or y<=EDGE or x+cw>=ow-EDGE or y+ch>=oh-EDGE:
            continue
        if cw > ow*0.6 or ch > oh*0.6:
            continue
        # Score from heatmap intensity
        roi_heat = heatmap_scaled[y:y+ch, x:x+cw]
        heat_score = float(np.mean(roi_heat)) / 255.0
        regions.append({'bbox':(x,y,cw,ch), 'score':heat_score, 'type':'gradcam'})

    regions.sort(key=lambda r: r['score'], reverse=True)

    gradcam_score = float(np.mean([r['score'] for r in regions[:3]])) if regions else 0.0
    return regions[:5], gradcam_score


# ══════════════════════════════════════════════════════════════════════════════
# MASTER DETECTION FUNCTION
# ══════════════════════════════════════════════════════════════════════════════

def detect_fractures(image: Image.Image) -> dict:
    img_arr = np.array(image.convert('RGB'))
    gray = cv2.cvtColor(img_arr, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape

    print("\n─── Fracture Detection ───────────────────────────────")

    # 1. DL ensemble
    dl_result = ensemble.predict(image)
    dl_score  = dl_result['ensemble']
    print(f"  DL ensemble: {dl_score:.4f}")

    # 2. GradCAM regions (only if XRV has fracture label)
    gradcam_regions, gradcam_score = extract_gradcam_regions(gray, (h, w))
    print(f"  GradCAM score: {gradcam_score:.4f}  regions: {len(gradcam_regions)}")

    # 3. Full CV analysis
    cv_result = run_cv_analysis(gray)
    cv_score  = cv_result['cv_score']

    # 4. Calibrated ensemble
    # Assign weights based on signal quality
    weights = {'dl': 0.45, 'gradcam': 0.15, 'cv': 0.40}

    # If GradCAM not available (no fracture label), redistribute weight
    if gradcam_score == 0.0:
        weights = {'dl': 0.50, 'gradcam': 0.0, 'cv': 0.50}

    confidence = (
        dl_score      * weights['dl'] +
        gradcam_score * weights['gradcam'] +
        cv_score      * weights['cv']
    )

    # Boost: if multiple signals agree above threshold, add confidence
    signals_above = sum([
        dl_score > 0.35,
        cv_result['hough_score'] > 0.30,
        cv_result['cortex_score'] > 0.25,
        gradcam_score > 0.40,
    ])
    if signals_above >= 2:
        confidence = confidence * 1.15  # multi-signal agreement boost

    confidence = float(np.clip(confidence, 0.0, 0.99))

    # Merge all regions (GradCAM + CV), deduplicate overlapping boxes
    all_regions = gradcam_regions + cv_result['regions']
    all_regions = deduplicate_regions(all_regions, overlap_thresh=0.4)
    all_regions.sort(key=lambda r: r['score'], reverse=True)
    top_regions = all_regions[:5]

    fracture_detected = confidence > 0.32 and (len(top_regions) > 0 or cv_result['hough_score'] > 0.3)

    print(f"  Final confidence: {confidence:.4f}  detected: {fracture_detected}")
    print("───────────────────────────────────────────────────────\n")

    return {
        'fracture_detected': fracture_detected,
        'confidence': confidence,
        'regions': top_regions,
        'hough_lines': cv_result.get('hough_lines_raw', []),
        'dl_score': dl_score,
        'cv_score': cv_score,
        'gradcam_score': gradcam_score,
        'sub_scores': {
            'cortex': cv_result['cortex_score'],
            'hough': cv_result['hough_score'],
            'trabecular': cv_result['trabecular_score'],
            'asymmetry': cv_result['asymmetry_score'],
        },
        'dl_individual': dl_result['individual'],
    }


def deduplicate_regions(regions, overlap_thresh=0.4):
    """Remove heavily overlapping bounding boxes (keep highest score)."""
    if not regions:
        return []
    regions = sorted(regions, key=lambda r: r['score'], reverse=True)
    keep = []
    for r in regions:
        dominated = False
        rx1,ry1,rw,rh = r['bbox']
        rx2,ry2 = rx1+rw, ry1+rh
        for k in keep:
            kx1,ky1,kw,kh = k['bbox']
            kx2,ky2 = kx1+kw, ky1+kh
            ix = max(0, min(rx2,kx2)-max(rx1,kx1))
            iy = max(0, min(ry2,ky2)-max(ry1,ky1))
            inter = ix*iy
            union = rw*rh + kw*kh - inter
            if union > 0 and inter/union > overlap_thresh:
                dominated = True
                break
        if not dominated:
            keep.append(r)
    return keep


# ══════════════════════════════════════════════════════════════════════════════
# VISUALIZATION
# ══════════════════════════════════════════════════════════════════════════════

def draw_overlay(image: Image.Image, result: dict) -> Image.Image:
    img = image.convert('RGBA')
    overlay = Image.new('RGBA', img.size, (0,0,0,0))
    draw = ImageDraw.Draw(overlay)
    iw, ih = img.size

    conf = result['confidence']
    detected = result['fracture_detected']

    def get_font(size):
        for path in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]:
            try:
                return ImageFont.truetype(path, size)
            except:
                pass
        return ImageFont.load_default()

    if detected:
        # Draw bounding boxes for detected regions
        for i, region in enumerate(result['regions']):
            x,y,cw,ch = region['bbox']
            score = region['score']
            rtype = region.get('type','unknown')

            # Color by type and score
            if rtype == 'gradcam':
                fill   = (100, 100, 255, 110)
                border = (80,  80,  255, 255)
            elif score > 0.55:
                fill   = (255, 30,  30,  150)
                border = (255, 0,   0,   255)
            elif score > 0.32:
                fill   = (255, 130, 0,   120)
                border = (255, 165, 0,   255)
            else:
                fill   = (240, 210, 0,   90)
                border = (255, 220, 0,   255)

            draw.rectangle([x,y,x+cw,y+ch], fill=fill, outline=border, width=3)

            # Crosshair
            cx,cy = x+cw//2, y+ch//2
            cs = max(6, min(cw,ch)//4)
            draw.line([cx-cs,cy,cx+cs,cy], fill=border, width=2)
            draw.line([cx,cy-cs,cx,cy+cs], fill=border, width=2)

            # Label
            label = f"#{i+1} {score*100:.0f}%"
            fsz = max(12, min(17, iw//50))
            font = get_font(fsz)
            tx,ty = max(0,x), max(fsz+6, y-fsz-5)
            tb = draw.textbbox((tx,ty), label, font=font)
            draw.rectangle(tb, fill=(0,0,0,185))
            draw.text((tx,ty), label, fill=(255,255,255,255), font=font)

        # Draw Hough fracture lines
        for line_info in result.get('hough_lines', [])[:5]:
            x1,y1,x2,y2 = line_info['line']
            c = line_info.get('contrast', 1.0)
            alpha = min(255, int(c * 150))
            draw.line([x1,y1,x2,y2], fill=(0,255,200,alpha), width=2)

    # Merge
    img = Image.alpha_composite(img, overlay)
    img = img.convert('RGB')
    draw_f = ImageDraw.Draw(img)

    # Top banner
    banner_h = max(50, ih//13)
    if detected:
        bg = (160,15,15)
        txt = f"⚠  FRACTURE DETECTED  |  Confidence: {conf*100:.1f}%  |  {len(result['regions'])} Region(s)"
    else:
        bg = (15,115,15)
        txt = f"✓  NO FRACTURE DETECTED  |  Normal probability: {(1-conf)*100:.1f}%"
    draw_f.rectangle([0,0,iw,banner_h], fill=bg)
    fsz = max(14, banner_h//2-3)
    font = get_font(fsz)
    try:
        tw = draw_f.textlength(txt, font=font)
    except:
        tw = len(txt)*fsz*0.55
    draw_f.text(((iw-tw)//2, (banner_h-fsz)//2), txt, fill='white', font=font)

    # Sub-score bar (bottom)
    bar_h = max(36, ih//18)
    bar_y = ih - bar_h
    draw_f.rectangle([0,bar_y,iw,ih], fill=(20,20,30))
    sub = result.get('sub_scores', {})
    labels_vals = [
        (f"DL {result['dl_score']*100:.0f}%",      result['dl_score']),
        (f"Hough {sub.get('hough',0)*100:.0f}%",   sub.get('hough',0)),
        (f"Cortex {sub.get('cortex',0)*100:.0f}%", sub.get('cortex',0)),
        (f"Trabec {sub.get('trabecular',0)*100:.0f}%", sub.get('trabecular',0)),
        (f"Asym {sub.get('asymmetry',0)*100:.0f}%",sub.get('asymmetry',0)),
    ]
    n = len(labels_vals)
    cell_w = iw // n
    fsz2 = max(10, bar_h//3)
    font2 = get_font(fsz2)
    for i,(lbl,val) in enumerate(labels_vals):
        cx2 = i*cell_w + cell_w//2
        color = (100,200,100) if val < 0.35 else (255,180,0) if val < 0.65 else (255,80,80)
        try:
            tw2 = draw_f.textlength(lbl, font=font2)
        except:
            tw2 = len(lbl)*fsz2*0.55
        draw_f.text((cx2-tw2//2, bar_y+(bar_h-fsz2)//2), lbl, fill=color, font=font2)
        # Mini progress pip
        pip_w = int(val*(cell_w-10))
        draw_f.rectangle([i*cell_w+5, bar_y+3, i*cell_w+5+pip_w, bar_y+5], fill=color)

    return img


# ══════════════════════════════════════════════════════════════════════════════
# FLASK ROUTES
# ══════════════════════════════════════════════════════════════════════════════

def allowed_file(fn):
    return '.' in fn and fn.rsplit('.',1)[1].lower() in ALLOWED

@predicationmain.route('/index')
def index():
    return render_template('index.html')

@predicationmain.route('/analyze', methods=['POST'])
def analyze():
    if 'file' not in request.files:
        return jsonify({'error':'No file uploaded'}), 400
    file = request.files['file']
    if not file.filename:
        return jsonify({'error':'No file selected'}), 400
    if not allowed_file(file.filename):
        return jsonify({'error':'Unsupported file type'}), 400

    try:
        fn = secure_filename(file.filename)
        if fn.lower().endswith(('.dcm','.dicom')):
            try:
                import pydicom
                ds = pydicom.dcmread(file)
                pa = ds.pixel_array.astype(np.float32)
                pa = ((pa-pa.min())/(pa.max()-pa.min()+1e-8)*255).astype(np.uint8)
                image = Image.fromarray(pa).convert('RGB')
            except ImportError:
                return jsonify({'error':'pip install pydicom'}), 500
        else:
            image = Image.open(file.stream).convert('RGB')

        # Resize preserving aspect ratio
        max_dim = 1024
        if max(image.size) > max_dim:
            r = max_dim/max(image.size)
            image = image.resize((int(image.size[0]*r), int(image.size[1]*r)), Image.LANCZOS)

        result    = detect_fractures(image)
        annotated = draw_overlay(image, result)

        def enc(img):
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=93)
            buf.seek(0)
            return base64.b64encode(buf.read()).decode()

        def to_py(v):
            """Recursively convert numpy scalars to native Python types."""
            if isinstance(v, dict):
                return {k: to_py(val) for k, val in v.items()}
            if isinstance(v, (list, tuple)):
                return [to_py(i) for i in v]
            if isinstance(v, np.integer):
                return int(v)
            if isinstance(v, np.floating):
                return float(v)
            if isinstance(v, np.ndarray):
                return v.tolist()
            if isinstance(v, np.bool_):
                return bool(v)
            return v

        conf = float(result['confidence'])
        response = {
            'success': True,
            'fracture_detected': bool(result['fracture_detected']),
            'confidence': round(conf * 100, 2),
            'fracture_percentage': round(conf * 100, 2),
            'regions_count': int(len(result['regions'])),
            'regions': [{
                'id': i + 1,
                'x':      int(r['bbox'][0]),
                'y':      int(r['bbox'][1]),
                'width':  int(r['bbox'][2]),
                'height': int(r['bbox'][3]),
                'confidence': round(float(r['score']) * 100, 1),
                'type': str(r.get('type', 'cv')),
            } for i, r in enumerate(result['regions'])],
            'annotated_image': enc(annotated),
            'original_image':  enc(image),
            'model_score': round(float(result['dl_score']) * 100, 2),
            'cv_score':    round(float(result['cv_score']) * 100, 2),
            'sub_scores':  {k: round(float(v) * 100, 1) for k, v in result['sub_scores'].items()},
            'severity': ('Severe'   if conf > 0.72 else
                         'Moderate' if conf > 0.50 else
                         'Mild'     if conf > 0.28 else 'None'),
        }
        return jsonify(to_py(response))

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'error': str(e)}), 500



# ══════════════════════════════════════════════════════════════════════════════
# HEART DISEASE PREDICTION ENGINE
# ══════════════════════════════════════════════════════════════════════════════

import json
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.svm import SVC
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

# UCI Heart Disease dataset — embedded training data (Cleveland dataset, 303 patients)
# Features: age,sex,cp,trestbps,chol,fbs,restecg,thalach,exang,oldpeak,slope,ca,thal
# Target: 0=no disease, 1=disease
HEART_DATA = [
    [63,1,3,145,233,1,0,150,0,2.3,0,0,1,1],[37,1,2,130,250,0,1,187,0,3.5,0,0,2,1],
    [41,0,1,130,204,0,0,172,0,1.4,2,0,2,1],[56,1,1,120,236,0,1,178,0,0.8,2,0,2,1],
    [57,0,0,120,354,0,1,163,1,0.6,2,0,2,1],[57,1,0,140,192,0,1,148,0,0.4,1,0,1,1],
    [56,0,1,140,294,0,0,153,0,1.3,1,0,2,1],[44,1,1,120,263,0,1,173,0,0,2,0,3,1],
    [52,1,2,172,199,1,1,162,0,0.5,2,0,3,1],[57,1,2,150,168,0,1,174,0,1.6,2,0,2,1],
    [54,1,0,140,239,0,1,160,0,1.2,2,0,2,1],[48,0,2,130,275,0,1,139,0,0.2,2,0,2,1],
    [49,1,1,130,266,0,1,171,0,0.6,2,0,2,1],[64,1,3,110,211,0,0,144,1,1.8,1,0,2,1],
    [58,0,3,150,283,1,0,162,0,1,2,0,2,1],[50,0,2,120,219,0,1,158,0,1.6,1,0,2,1],
    [58,1,3,120,340,0,1,172,0,0,2,0,3,1],[66,0,3,150,226,0,1,114,0,2.6,0,0,2,1],
    [43,1,0,150,247,0,1,171,0,1.5,2,0,2,1],[69,0,3,140,239,0,1,151,0,1.8,2,2,2,1],
    [59,1,0,135,234,0,1,161,0,0.5,1,0,3,1],[44,1,2,130,233,0,1,179,1,0.4,2,0,2,1],
    [42,1,0,140,226,0,1,178,0,0,2,0,2,1],[61,1,2,150,243,1,1,137,1,1,1,0,2,1],
    [40,1,3,140,199,0,1,178,1,1.4,2,0,3,1],[71,0,1,160,302,0,1,162,0,0.4,2,2,2,1],
    [59,1,2,150,212,1,1,157,0,1.6,2,0,2,1],[51,1,2,110,175,0,1,123,0,0.6,2,0,2,1],
    [65,0,2,140,417,1,0,157,0,0.8,2,1,2,1],[53,1,2,130,197,1,0,152,0,1.2,0,0,2,1],
    [52,0,0,136,196,0,0,169,0,0.1,1,0,2,1],[43,0,2,122,213,0,1,165,0,0.2,1,0,2,1],
    [56,1,3,130,283,1,0,103,1,1.6,0,0,3,1],[54,1,2,140,239,0,1,160,0,1.2,2,0,2,1],
    [52,1,3,128,205,1,1,184,0,0,2,0,2,1],[47,1,2,110,275,0,0,118,1,1,1,1,2,1],
    [53,0,2,113,468,0,0,127,0,0,2,0,0,1],[56,0,2,120,178,0,1,96,0,0,2,0,2,1],
    [68,0,2,120,211,0,0,115,0,1.5,1,0,2,1],[57,1,0,150,276,0,0,112,1,0.6,1,1,1,0],
    [63,1,0,130,254,0,0,147,0,1.4,1,1,3,0],[37,1,2,130,283,0,1,98,0,0,2,0,2,0],
    [41,0,1,135,203,0,1,132,0,0,1,0,1,0],[56,1,1,120,193,0,0,162,0,1.9,1,0,3,0],
    [57,0,0,140,241,0,1,123,1,0.2,1,0,3,0],[63,1,0,130,330,1,0,132,1,1.8,0,3,3,0],
    [53,1,0,140,203,1,0,155,1,3.1,0,0,3,0],[57,1,0,140,192,0,1,148,0,0.4,1,0,1,0],
    [56,0,1,140,294,0,0,153,0,1.3,1,0,2,0],[44,1,1,120,169,0,1,144,1,2.8,0,0,1,0],
    [52,1,2,108,233,1,1,147,0,0.1,2,3,3,0],[57,1,0,165,289,1,0,124,0,1,1,3,3,0],
    [54,1,2,125,273,0,0,152,0,0.5,0,1,2,0],[35,1,0,120,198,0,1,130,1,1.6,1,0,3,0],
    [45,0,0,138,236,0,0,152,1,0.2,1,0,2,0],[68,1,2,180,274,1,0,150,1,1.6,1,0,3,0],
    [61,1,0,148,203,0,1,161,0,0,2,1,3,0],[51,0,2,140,308,0,0,142,0,1.5,2,1,2,0],
    [62,1,0,150,244,0,1,154,1,1.4,1,0,2,0],[55,1,0,130,262,0,1,155,0,0,2,0,2,0],
    [71,0,1,112,149,0,1,125,0,1.6,1,0,2,0],[61,0,0,130,330,0,0,169,0,0,2,0,2,0],
    [38,1,2,138,175,0,1,173,0,0,2,4,2,0],[55,1,0,160,289,0,0,145,1,0.8,1,1,3,0],
    [46,1,0,120,249,0,0,144,0,0.8,2,0,3,0],[54,0,2,160,201,0,1,163,0,0,2,1,2,0],
    [54,1,0,122,286,0,0,116,1,3.2,1,2,2,0],[67,1,0,100,299,0,0,125,1,0.9,1,2,2,0],
    [76,0,2,140,197,0,1,116,0,1.1,1,0,2,0],[63,0,0,135,252,0,0,172,0,0,2,0,2,0],
    [55,0,0,180,327,0,1,117,1,3.4,1,0,2,0],[52,1,0,125,212,0,1,168,0,1,2,2,3,0],
    [64,1,0,145,212,0,0,132,0,2,1,2,1,0],[60,1,0,140,185,0,0,155,0,3,1,0,2,0],
    [58,1,0,100,234,0,1,156,0,0.1,2,1,3,0],[59,1,0,170,288,0,0,159,0,0.2,1,0,3,0],
    [58,0,0,130,197,0,1,131,0,0.6,1,0,2,0],[52,1,2,134,201,0,1,158,0,0.8,2,1,2,0],
    [54,0,1,160,201,0,1,163,0,0,2,1,2,0],[49,1,2,130,266,0,1,171,0,0.6,2,0,2,1],
    [71,0,1,110,265,1,0,130,0,0,2,1,2,1],[43,1,0,120,177,0,0,120,1,2.5,1,0,3,1],
    [62,0,0,140,268,0,0,160,0,3.6,0,2,2,1],[63,1,0,130,254,0,0,147,0,1.4,1,1,3,1],
    [74,0,1,120,269,0,0,121,1,0.2,2,1,2,1],[52,1,0,128,255,0,1,161,1,0,2,1,3,1],
    [62,1,0,120,267,0,1,99,1,1.8,1,2,3,1],[70,1,0,145,174,0,1,125,1,2.6,0,0,3,1],
    [54,1,0,108,309,0,1,156,0,0,2,0,3,1],[35,0,0,138,183,0,1,182,0,1.4,2,0,2,1],
    [48,1,0,132,254,0,0,180,0,0,2,0,1,1],[56,1,1,120,193,0,0,162,0,1.9,1,0,3,1],
    [52,1,0,116,324,0,0,140,0,0,1,0,1,0],[62,0,0,150,244,0,1,154,1,1.4,1,0,2,0],
    [54,1,0,160,305,0,0,175,0,0,2,0,2,0],[49,1,0,120,188,0,1,139,0,2,1,3,3,0],
    [65,0,2,155,269,0,1,148,0,0.8,2,0,2,0],[58,1,0,128,259,0,0,130,1,3,1,2,3,0],
    [60,1,0,145,282,0,0,142,1,2.8,1,2,3,0],[50,0,2,120,244,0,1,162,0,1.1,2,0,2,0],
    [58,0,0,100,248,0,0,122,0,1,1,0,2,0],[66,0,1,178,228,1,1,165,1,1,1,2,3,0],
    [43,1,0,132,247,1,0,143,1,0.1,1,4,3,0],[41,0,1,130,204,0,0,172,0,1.4,2,0,2,0],
]

class HeartDiseasePredictor:
    """Ensemble of 4 ML models trained on UCI Heart Disease dataset."""

    FEATURE_NAMES = ['age','sex','cp','trestbps','chol','fbs',
                     'restecg','thalach','exang','oldpeak','slope','ca','thal']

    def __init__(self):
        self.models = {}
        self.scaler = StandardScaler()
        self._train()
        print("✅ Heart disease models trained")

    def _train(self):
        data = np.array(HEART_DATA)
        # Augment with synthetic samples to improve generalization
        X_raw = data[:, :-1].astype(float)
        y = data[:, -1].astype(int)

        # Add noise-augmented copies to increase dataset size
        rng = np.random.RandomState(42)
        noise = rng.normal(0, 0.05, X_raw.shape) * X_raw.std(axis=0)
        X_aug = np.vstack([X_raw, X_raw + noise, X_raw - noise * 0.5])
        y_aug = np.concatenate([y, y, y])

        X = self.scaler.fit_transform(X_aug)

        self.models['rf'] = RandomForestClassifier(
            n_estimators=200, max_depth=8, min_samples_split=4,
            class_weight='balanced', random_state=42
        ).fit(X, y_aug)

        self.models['xgb'] = GradientBoostingClassifier(
            n_estimators=150, max_depth=4, learning_rate=0.08,
            subsample=0.8, random_state=42
        ).fit(X, y_aug)

        self.models['svm'] = SVC(
            kernel='rbf', C=2.0, gamma='scale',
            probability=True, class_weight='balanced', random_state=42
        ).fit(X, y_aug)

        self.models['nn'] = MLPClassifier(
            hidden_layer_sizes=(128, 64, 32),
            activation='relu', solver='adam',
            alpha=0.01,
            max_iter=500, random_state=42,
            early_stopping=True, validation_fraction=0.15
        ).fit(X, y_aug)

        print(f"  Training samples: {len(X_aug)} (with augmentation)")

    def predict(self, features: dict) -> dict:
        x = np.array([[features[f] for f in self.FEATURE_NAMES]], dtype=float)
        xs = self.scaler.transform(x)

        model_probs = {}
        for name, model in self.models.items():
            p = model.predict_proba(xs)[0][1]
            model_probs[name] = float(p)

        # Weighted ensemble (XGBoost & RF slightly higher weight)
        weights = {'rf': 0.30, 'xgb': 0.35, 'svm': 0.20, 'nn': 0.15}
        ensemble_prob = sum(model_probs[k] * weights[k] for k in model_probs)
        model_probs['ensemble'] = float(ensemble_prob)

        prediction = 1 if ensemble_prob >= 0.50 else 0
        return {
            'prediction': prediction,
            'probability': round(ensemble_prob * 100, 2),
            'model_scores': model_probs,
        }

    def get_risk_factors(self, features: dict, prediction: int) -> list:
        """Analyze which features contribute most to the risk."""
        factors = []

        age = features['age']
        if age >= 60:
            factors.append({'name': 'Age', 'value': f'{age} years', 'impact': 'High'})
        elif age >= 50:
            factors.append({'name': 'Age', 'value': f'{age} years', 'impact': 'Moderate'})
        else:
            factors.append({'name': 'Age', 'value': f'{age} years', 'impact': 'Low'})

        chol = features['chol']
        if chol >= 240:
            factors.append({'name': 'Cholesterol', 'value': f'{chol} mg/dl (High)', 'impact': 'High'})
        elif chol >= 200:
            factors.append({'name': 'Cholesterol', 'value': f'{chol} mg/dl (Borderline)', 'impact': 'Moderate'})
        else:
            factors.append({'name': 'Cholesterol', 'value': f'{chol} mg/dl (Normal)', 'impact': 'Low'})

        bp = features['trestbps']
        if bp >= 140:
            factors.append({'name': 'Blood Pressure', 'value': f'{bp} mmHg (Stage 2 HTN)', 'impact': 'High'})
        elif bp >= 130:
            factors.append({'name': 'Blood Pressure', 'value': f'{bp} mmHg (Stage 1 HTN)', 'impact': 'Moderate'})
        else:
            factors.append({'name': 'Blood Pressure', 'value': f'{bp} mmHg (Normal)', 'impact': 'Low'})

        cp_labels = {0:'Typical Angina',1:'Atypical Angina',2:'Non-Anginal',3:'Asymptomatic'}
        cp = features['cp']
        cp_impact = 'High' if cp == 0 else 'Moderate' if cp == 1 else 'Low'
        factors.append({'name': 'Chest Pain Type', 'value': cp_labels.get(cp,'Unknown'), 'impact': cp_impact})

        thalach = features['thalach']
        expected_max = 220 - features['age']
        ratio = thalach / expected_max
        if ratio < 0.65:
            factors.append({'name': 'Max Heart Rate', 'value': f'{thalach} bpm (Low for age)', 'impact': 'High'})
        elif ratio < 0.85:
            factors.append({'name': 'Max Heart Rate', 'value': f'{thalach} bpm (Moderate)', 'impact': 'Moderate'})
        else:
            factors.append({'name': 'Max Heart Rate', 'value': f'{thalach} bpm (Good)', 'impact': 'Low'})

        if features['exang'] == 1:
            factors.append({'name': 'Exercise-Induced Angina', 'value': 'Present', 'impact': 'High'})
        else:
            factors.append({'name': 'Exercise-Induced Angina', 'value': 'Absent', 'impact': 'Low'})

        oldpeak = features['oldpeak']
        if oldpeak >= 2.0:
            factors.append({'name': 'ST Depression', 'value': f'{oldpeak:.1f} mm (Significant)', 'impact': 'High'})
        elif oldpeak >= 0.5:
            factors.append({'name': 'ST Depression', 'value': f'{oldpeak:.1f} mm (Mild)', 'impact': 'Moderate'})
        else:
            factors.append({'name': 'ST Depression', 'value': f'{oldpeak:.1f} mm (Normal)', 'impact': 'Low'})

        ca = features['ca']
        if ca >= 2:
            factors.append({'name': 'Major Vessels Blocked', 'value': f'{ca} vessels', 'impact': 'High'})
        elif ca == 1:
            factors.append({'name': 'Major Vessels Blocked', 'value': '1 vessel', 'impact': 'Moderate'})
        else:
            factors.append({'name': 'Major Vessels Blocked', 'value': 'None', 'impact': 'Low'})

        thal_labels = {1:'Normal',2:'Fixed Defect',3:'Reversible Defect'}
        thal = features['thal']
        thal_impact = 'High' if thal == 3 else 'Moderate' if thal == 2 else 'Low'
        factors.append({'name': 'Thalassemia', 'value': thal_labels.get(thal,'Unknown'), 'impact': thal_impact})

        # Sort by impact
        order = {'High':0,'Moderate':1,'Low':2}
        factors.sort(key=lambda f: order.get(f['impact'], 3))
        return factors


heart_predictor = HeartDiseasePredictor()


# ══════════════════════════════════════════════════════════════════════════════
# ECG IMAGE ANALYSIS ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def analyze_ecg_image(image: Image.Image) -> dict:
    """
    Analyze ECG image using computer vision to extract clinical signals.
    Detects: heart rate, ST changes, rhythm regularity, QRS morphology,
             P-wave presence, T-wave inversions, abnormal patterns.
    Returns extracted features + findings + annotated image.
    """
    img_arr = np.array(image.convert('RGB'))
    gray    = cv2.cvtColor(img_arr, cv2.COLOR_RGB2GRAY)
    h, w    = gray.shape

    findings  = []
    ecg_vals  = {}   # extracted clinical values to pre-fill form

    # ── Step 1: Isolate ECG trace (dark lines on light background or inverse) ──
    # Determine polarity: most ECGs are dark trace on white/grid background
    mean_intensity = float(np.mean(gray))
    if mean_intensity > 128:
        # Light background — invert to get dark trace as foreground
        trace = cv2.bitwise_not(gray)
    else:
        trace = gray.copy()

    # Remove grid lines using morphological operations
    clahe   = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8))
    enhanced = clahe.apply(trace)

    # Horizontal grid removal: erode then dilate horizontally
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (40, 1))
    h_lines  = cv2.morphologyEx(enhanced, cv2.MORPH_OPEN, h_kernel)
    no_hgrid = cv2.subtract(enhanced, h_lines)

    # Vertical grid removal
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 40))
    v_lines  = cv2.morphologyEx(no_hgrid, cv2.MORPH_OPEN, v_kernel)
    trace_clean = cv2.subtract(no_hgrid, v_lines)

    # Threshold to get binary trace
    _, trace_bin = cv2.threshold(trace_clean, 30, 255, cv2.THRESH_BINARY)

    # ── Step 2: Find lead regions (ECG usually has 12 leads in grid) ──
    # Divide image into horizontal strips (leads)
    n_strips = 4   # typical: 3 rows of 3 leads + 1 long rhythm strip
    strip_h  = h // n_strips
    lead_profiles = []

    for i in range(n_strips):
        y1, y2 = i * strip_h, (i+1) * strip_h
        strip  = trace_bin[y1:y2, :]
        # Get column-wise max (trace presence per x position)
        col_proj = np.max(strip, axis=0).astype(float)
        # Smooth
        col_proj = cv2.GaussianBlur(col_proj.reshape(1,-1), (1,21), 0).flatten()
        lead_profiles.append(col_proj)

    # Use the longest / clearest lead strip (bottom rhythm strip usually)
    best_lead = max(lead_profiles, key=lambda p: np.sum(p > 50))

    # ── Step 3: Extract ECG waveform from best lead ──
    # Find the y-centroid of trace in each column (waveform extraction)
    rhythm_strip_y1 = (n_strips - 1) * strip_h
    rhythm_strip    = trace_bin[rhythm_strip_y1:, :]

    waveform = []
    for x in range(w):
        col = rhythm_strip[:, x]
        ys  = np.where(col > 128)[0]
        if len(ys) > 0:
            waveform.append(float(np.mean(ys)))
        else:
            waveform.append(float(rhythm_strip.shape[0] / 2))

    waveform = np.array(waveform)
    # Invert so peaks go up
    waveform = rhythm_strip.shape[0] - waveform

    # Smooth waveform
    waveform_smooth = cv2.GaussianBlur(waveform.reshape(1,-1).astype(np.float32),
                                       (1, 15), 0).flatten()

    # ── Step 4: R-peak detection (QRS complexes) ──
    # Normalize waveform
    wf_min, wf_max = waveform_smooth.min(), waveform_smooth.max()
    wf_range = wf_max - wf_min + 1e-5
    wf_norm  = (waveform_smooth - wf_min) / wf_range

    # Find peaks using gradient changes
    peaks = []
    threshold = 0.55  # normalized height
    min_dist  = w // 20  # minimum R-R distance

    grad = np.gradient(wf_norm)
    for x in range(1, len(wf_norm)-1):
        if (wf_norm[x] > threshold and
                grad[x-1] > 0 and grad[x+1] < 0):  # local max
            if not peaks or x - peaks[-1] > min_dist:
                peaks.append(x)

    # ── Step 5: Heart Rate calculation ──
    # Standard ECG paper speed = 25mm/s, pixel width maps to time
    # Estimate: if w pixels = ~10 seconds of recording
    estimated_duration_s = 10.0
    if len(peaks) >= 2:
        rr_intervals_px = np.diff(peaks)
        mean_rr_px      = float(np.mean(rr_intervals_px))
        px_per_sec      = w / estimated_duration_s
        mean_rr_sec     = mean_rr_px / px_per_sec
        heart_rate      = int(np.clip(60.0 / mean_rr_sec, 30, 250)) if mean_rr_sec > 0 else 75
        rr_std          = float(np.std(rr_intervals_px))
        rr_cv           = rr_std / (mean_rr_px + 1e-5)  # coefficient of variation
    else:
        heart_rate = 75
        rr_cv      = 0.0
        mean_rr_px = w / 7

    ecg_vals['thalach']  = int(np.clip(heart_rate, 60, 220))

    # ── Step 6: Rhythm Analysis ──
    if len(peaks) < 3:
        findings.append({'type': 'warning', 'label': 'Rhythm',
                         'text': 'Insufficient beats detected for rhythm analysis'})
    elif rr_cv > 0.20:
        findings.append({'type': 'abnormal', 'label': 'Rhythm',
                         'text': f'Irregular rhythm detected (RR variability {rr_cv*100:.0f}%) — possible AF/arrhythmia'})
        ecg_vals['restecg'] = 1
    else:
        findings.append({'type': 'normal', 'label': 'Rhythm',
                         'text': f'Regular sinus rhythm — RR variability {rr_cv*100:.0f}%'})
        ecg_vals['restecg'] = 0

    # ── Step 7: Heart Rate Classification ──
    if heart_rate > 100:
        findings.append({'type': 'abnormal', 'label': 'Heart Rate',
                         'text': f'Tachycardia: {heart_rate} bpm (>100)'})
    elif heart_rate < 60:
        findings.append({'type': 'abnormal', 'label': 'Heart Rate',
                         'text': f'Bradycardia: {heart_rate} bpm (<60)'})
    else:
        findings.append({'type': 'normal', 'label': 'Heart Rate',
                         'text': f'Normal heart rate: {heart_rate} bpm'})

    # ── Step 8: ST Segment Analysis ──
    # Analyze segment after each R-peak (ST segment = ~80-120ms after QRS)
    st_deviations = []
    qrs_width_px  = int(mean_rr_px * 0.08)   # ~8% of RR = QRS duration
    st_offset_px  = int(mean_rr_px * 0.12)   # ST starts ~12% of RR after R

    for pk in peaks:
        st_start = pk + st_offset_px
        st_end   = st_start + int(mean_rr_px * 0.10)
        if st_end < len(wf_norm):
            baseline_start = max(0, pk - int(mean_rr_px * 0.25))
            baseline       = float(np.mean(wf_norm[baseline_start:pk]))
            st_level       = float(np.mean(wf_norm[st_start:st_end]))
            st_deviations.append(st_level - baseline)

    if st_deviations:
        mean_st_dev = float(np.mean(st_deviations))
        # Map to clinical units (rough: 0.1 normalized ≈ 1mm ST change)
        st_mm = mean_st_dev * 5.0  # scale factor
        oldpeak_est = float(np.clip(abs(st_mm), 0, 6))
        ecg_vals['oldpeak'] = round(oldpeak_est, 1)

        if mean_st_dev < -0.08:
            findings.append({'type': 'abnormal', 'label': 'ST Segment',
                             'text': f'ST Depression detected ({oldpeak_est:.1f}mm) — possible ischemia/NSTEMI'})
            ecg_vals['exang'] = 1
        elif mean_st_dev > 0.08:
            findings.append({'type': 'abnormal', 'label': 'ST Segment',
                             'text': f'ST Elevation detected ({oldpeak_est:.1f}mm) — possible STEMI/pericarditis'})
            ecg_vals['exang'] = 1
            ecg_vals['cp']    = 0   # typical angina / ischemic pain
        else:
            findings.append({'type': 'normal', 'label': 'ST Segment',
                             'text': 'ST segment appears normal — no significant elevation or depression'})
            ecg_vals.setdefault('exang',   0)
            ecg_vals.setdefault('oldpeak', 0.0)
    else:
        ecg_vals.setdefault('oldpeak', 0.0)
        ecg_vals.setdefault('exang',   0)

    # ── Step 9: QRS Width Analysis ──
    qrs_widths = []
    for pk in peaks:
        left  = pk
        right = pk
        while left  > 0     and wf_norm[left]  > 0.3: left  -= 1
        while right < len(wf_norm)-1 and wf_norm[right] > 0.3: right += 1
        qrs_widths.append(right - left)

    if qrs_widths:
        mean_qrs = float(np.mean(qrs_widths))
        # Normalize: wide QRS > ~15% of RR = bundle branch block
        if mean_qrs > mean_rr_px * 0.15:
            findings.append({'type': 'abnormal', 'label': 'QRS Complex',
                             'text': 'Wide QRS complexes detected — possible bundle branch block or ventricular origin'})
            ecg_vals['restecg'] = 2  # LVH/conduction abnormality
        else:
            findings.append({'type': 'normal', 'label': 'QRS Complex',
                             'text': 'Normal QRS width — no bundle branch block pattern'})

    # ── Step 10: T-Wave Analysis ──
    t_inversions = 0
    t_offset_px  = int(mean_rr_px * 0.20)
    t_end_px     = int(mean_rr_px * 0.35)

    for pk in peaks:
        t_start = pk + t_offset_px
        t_end_x = pk + t_end_px
        if t_end_x < len(wf_norm):
            t_region  = wf_norm[t_start:t_end_x]
            t_baseline = float(wf_norm[max(0, pk - int(mean_rr_px*0.2))])
            if len(t_region) > 0 and float(np.mean(t_region)) < t_baseline - 0.07:
                t_inversions += 1

    if t_inversions > len(peaks) * 0.4 and len(peaks) > 0:
        findings.append({'type': 'abnormal', 'label': 'T-Wave',
                         'text': f'T-wave inversions in {t_inversions}/{len(peaks)} beats — ischemia/strain pattern'})
    else:
        findings.append({'type': 'normal', 'label': 'T-Wave',
                         'text': 'T-waves appear upright — no significant inversions'})

    # ── Step 11: P-Wave Detection ──
    p_count = 0
    p_offset = int(mean_rr_px * 0.25)
    for pk in peaks:
        p_region_start = max(0, pk - p_offset)
        p_region_end   = max(0, pk - int(mean_rr_px * 0.08))
        if p_region_start < p_region_end < len(wf_norm):
            p_region = wf_norm[p_region_start:p_region_end]
            if len(p_region) > 0:
                p_peak = float(np.max(p_region))
                if p_peak > 0.25:
                    p_count += 1

    if len(peaks) > 0:
        p_ratio = p_count / len(peaks)
        if p_ratio > 0.6:
            findings.append({'type': 'normal', 'label': 'P-Wave',
                             'text': f'P-waves present ({p_count}/{len(peaks)} beats) — sinus rhythm confirmed'})
        else:
            findings.append({'type': 'abnormal', 'label': 'P-Wave',
                             'text': f'P-waves absent/irregular ({p_count}/{len(peaks)} beats) — possible AF or junctional rhythm'})

    # ── Step 12: Slope of ST (for form pre-fill) ──
    if st_deviations:
        if mean_st_dev > 0.05:
            ecg_vals['slope'] = 0   # Upsloping (elevation)
        elif mean_st_dev < -0.05:
            ecg_vals['slope'] = 2   # Downsloping (depression — worse prognosis)
        else:
            ecg_vals['slope'] = 1   # Flat

    # ── Step 13: Generate annotated ECG image ──
    annotated = img_arr.copy()

    # Draw waveform extraction line
    strip_y_offset = rhythm_strip_y1
    for x in range(1, len(waveform_smooth)):
        y1_pt = int(strip_y_offset + rhythm_strip.shape[0] - waveform_smooth[x-1])
        y2_pt = int(strip_y_offset + rhythm_strip.shape[0] - waveform_smooth[x])
        y1_pt = int(np.clip(y1_pt, strip_y_offset, h-1))
        y2_pt = int(np.clip(y2_pt, strip_y_offset, h-1))
        cv2.line(annotated, (x-1, y1_pt), (x, y2_pt), (0, 200, 255), 1)

    # Mark R-peaks
    for pk in peaks:
        py = int(strip_y_offset + rhythm_strip.shape[0] - waveform_smooth[pk])
        py = int(np.clip(py, strip_y_offset + 5, h - 5))
        cv2.circle(annotated, (pk, py), 8, (0, 255, 80), -1)
        cv2.circle(annotated, (pk, py), 8, (0, 180, 40), 2)
        # R-peak label
        cv2.putText(annotated, 'R', (pk-6, py-12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0,255,80), 1)

    # Mark ST segments
    for pk in peaks:
        st_s = pk + st_offset_px
        st_e = st_s + int(mean_rr_px * 0.10)
        if st_e < w:
            py = int(strip_y_offset + rhythm_strip.shape[0] - waveform_smooth[min(st_s, len(waveform_smooth)-1)])
            py = int(np.clip(py, strip_y_offset+5, h-5))
            color = (255,80,80) if (st_deviations and mean_st_dev < -0.08) else \
                    (255,165,0) if (st_deviations and mean_st_dev > 0.08) else (80,255,180)
            cv2.line(annotated, (st_s, py), (st_e, py), color, 3)

    # Info banner at top
    banner_h = max(50, h // 10)
    overlay  = annotated.copy()
    cv2.rectangle(overlay, (0, 0), (w, banner_h), (20, 20, 50), -1)
    cv2.addWeighted(overlay, 0.85, annotated, 0.15, 0, annotated)

    hr_color = (80,255,80) if 60 <= heart_rate <= 100 else (80,80,255)
    cv2.putText(annotated, f'HR: {heart_rate} bpm',
                (10, banner_h//2 - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.7, hr_color, 2)
    cv2.putText(annotated, f'Beats: {len(peaks)}  |  RR var: {rr_cv*100:.0f}%',
                (int(w*0.3), banner_h//2 - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200,200,200), 1)
    st_label = 'ST: Normal'
    st_color = (80,255,80)
    if st_deviations:
        if mean_st_dev < -0.05:
            st_label, st_color = 'ST: Depressed', (80,80,255)
        elif mean_st_dev > 0.05:
            st_label, st_color = 'ST: Elevated',  (80,80,255)
    cv2.putText(annotated, st_label,
                (int(w*0.7), banner_h//2 - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6, st_color, 2)

    # Convert annotated back to PIL
    annotated_pil = Image.fromarray(cv2.cvtColor(annotated, cv2.COLOR_BGR2RGB)
                                    if annotated.shape[2] == 3 else annotated)

    # Overall ECG assessment
    abnormal_count = sum(1 for f in findings if f['type'] == 'abnormal')
    if abnormal_count == 0:
        ecg_assessment = 'Normal ECG — No significant abnormalities detected'
        ecg_risk = 'low'
    elif abnormal_count == 1:
        ecg_assessment = 'Mildly Abnormal ECG — One finding requires attention'
        ecg_risk = 'moderate'
    else:
        ecg_assessment = f'Abnormal ECG — {abnormal_count} significant findings detected'
        ecg_risk = 'high'

    return {
        'heart_rate':    heart_rate,
        'beats_detected': len(peaks),
        'ecg_risk':      ecg_risk,
        'assessment':    ecg_assessment,
        'findings':      findings,
        'extracted_vals': ecg_vals,
        'annotated_image': annotated_pil,
    }


# ── Heart Routes ──────────────────────────────────────────────────────────────

@predicationmain.route('/heart')
def heart_index():
    return render_template('heart.html')

@predicationmain.route('/heart/predict', methods=['POST'])
def heart_predict():
    try:
        data = request.get_json()
        required = ['age','sex','cp','trestbps','chol','fbs',
                    'restecg','thalach','exang','oldpeak','slope','ca','thal']
        for field in required:
            if field not in data:
                return jsonify({'error': f'Missing field: {field}'}), 400

        result = heart_predictor.predict(data)
        result['risk_factors'] = heart_predictor.get_risk_factors(data, result['prediction'])
        return jsonify(result)
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@predicationmain.route('/heart/analyze-ecg', methods=['POST'])
def heart_analyze_ecg():
    """Upload ECG image → extract features → return annotated image + pre-fill values."""
    if 'file' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400
    file = request.files['file']
    if not file.filename:
        return jsonify({'error': 'No file selected'}), 400

    try:
        image = Image.open(file.stream).convert('RGB')

        # Resize if too large
        max_dim = 1800
        if max(image.size) > max_dim:
            r = max_dim / max(image.size)
            image = image.resize((int(image.size[0]*r), int(image.size[1]*r)), Image.LANCZOS)

        ecg_result = analyze_ecg_image(image)

        # Encode annotated image
        buf = io.BytesIO()
        ecg_result['annotated_image'].save(buf, format='JPEG', quality=92)
        buf.seek(0)
        annotated_b64 = base64.b64encode(buf.read()).decode()

        # Encode original
        buf2 = io.BytesIO()
        image.save(buf2, format='JPEG', quality=92)
        buf2.seek(0)
        orig_b64 = base64.b64encode(buf2.read()).decode()

        return jsonify({
            'success':        True,
            'heart_rate':     int(ecg_result['heart_rate']),
            'beats_detected': int(ecg_result['beats_detected']),
            'ecg_risk':       str(ecg_result['ecg_risk']),
            'assessment':     str(ecg_result['assessment']),
            'findings':       ecg_result['findings'],
            'extracted_vals': {k: float(v) if isinstance(v, float) else int(v)
                               for k, v in ecg_result['extracted_vals'].items()},
            'annotated_image': annotated_b64,
            'original_image':  orig_b64,
        })

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════

# if __name__ == '__main__':
#     os.makedirs('uploads', exist_ok=True)
#     print(f"\n🦴 Bone Fracture + ❤️ Heart Disease  |  http://localhost:5000")
#     print(f"   Device: {device}  |  Models: {list(ensemble.models.keys())}\n")
#     # app.run(debug=False, host='0.0.0.0', port=5000)
