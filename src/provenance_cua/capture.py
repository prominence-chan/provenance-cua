"""Pictures of one window, never the whole screen: ScreenCaptureKit's desktop-independent window capture works
when the window is covered by others. Crops, refs drawn as boxes (set-of-marks), JPEG files under shot#N handles,
and on-device OCR (Vision) that maps recognised text back to screen points."""
import io
import os
import threading

import Quartz

SHOT_DIR = os.path.join(os.environ.get("TMPDIR", "/tmp"), "provenance-cua-shots")
_inited = False


def _init():
    global _inited
    if not _inited:
        from AppKit import NSApplication
        NSApplication.sharedApplication()  # ScreenCaptureKit needs the window server connection set up
        _inited = True


def permitted():
    return bool(Quartz.CGPreflightScreenCaptureAccess())


def _wait(fn, *args, timeout=6.0):
    ev, box = threading.Event(), {}

    def done(*res):
        box["res"] = res
        ev.set()

    fn(*args, done)
    if not ev.wait(timeout):
        raise RuntimeError("screen capture timed out")
    return box["res"]


def window_image(wid, scale=2.0):
    """(CGImage, frame in points) of one window, or raises with a reason."""
    _init()
    import ScreenCaptureKit as SCK
    content, err = _wait(SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_,
                         True, False)
    if content is None:
        raise RuntimeError(f"screen capture unavailable ({err}); Screen Recording permission?")
    win = next((w for w in content.windows() if w.windowID() == wid), None)
    if win is None:
        raise RuntimeError("that window can't be captured (closed or on another display)")
    fr = win.frame()
    flt = SCK.SCContentFilter.alloc().initWithDesktopIndependentWindow_(win)
    cfg = SCK.SCStreamConfiguration.alloc().init()
    cfg.setWidth_(max(1, int(fr.size.width * scale)))
    cfg.setHeight_(max(1, int(fr.size.height * scale)))
    cfg.setShowsCursor_(False)
    if hasattr(cfg, "setIgnoreShadowsSingleWindow_"):
        cfg.setIgnoreShadowsSingleWindow_(True)
    img, err = _wait(SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_, flt, cfg)
    if img is None:
        raise RuntimeError(f"capture failed ({err})")
    return img, (fr.origin.x, fr.origin.y, fr.size.width, fr.size.height)


def to_pil(img):
    from PIL import Image
    data = Quartz.CFDataCreateMutable(None, 0)
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(dest, img, None)
    Quartz.CGImageDestinationFinalize(dest)
    return Image.open(io.BytesIO(bytes(data))).convert("RGB")


def image_tokens(w, h):
    """Rough Claude image-token cost of a w x h picture (it is scaled to <= 1568 px long side and ~1.15 MP)."""
    s = min(1.0, 1568 / max(w, h), (1_150_000 / (w * h)) ** 0.5)
    return int(-(-(round(w * s) * round(h * s)) // 750))


class Shot:
    """A saved picture and the part of the screen (points) it shows, so its pixels map back to the screen."""

    def __init__(self, n, path, area, size):
        self.n, self.path, self.area, self.size = n, path, area, size

    def to_screen(self, x, y):
        ax_, ay, aw, ah = self.area
        return (ax_ + x * aw / self.size[0], ay + y * ah / self.size[1])

    def to_pixels(self, sx, sy):
        ax_, ay, aw, ah = self.area
        return ((sx - ax_) * self.size[0] / aw, (sy - ay) * self.size[1] / ah)


def make(n, img, frame, *, region=None, max_side=1024, marks=None, quality=70, grid=False):
    """Crop (region in screen points), scale to max_side, draw marks [(label, (x,y,w,h) screen pts)], save JPEG."""
    from PIL import ImageDraw, ImageFont
    pic = to_pil(img)
    area = frame
    k = pic.width / max(frame[2], 1)  # pixels per point
    if region:
        x0, y0, x1, y1 = region
        x0, y0 = max(x0, frame[0]), max(y0, frame[1])
        x1, y1 = min(x1, frame[0] + frame[2]), min(y1, frame[1] + frame[3])
        if x1 - x0 >= 4 and y1 - y0 >= 4:
            pic = pic.crop((int((x0 - frame[0]) * k), int((y0 - frame[1]) * k), int((x1 - frame[0]) * k), int((y1 - frame[1]) * k)))
            area = (x0, y0, x1 - x0, y1 - y0)
    s = min(1.0, max_side / max(pic.width, pic.height))
    if s < 1:
        pic = pic.resize((max(1, round(pic.width * s)), max(1, round(pic.height * s))))
    shot = Shot(n, "", area, pic.size)
    if marks:
        d = ImageDraw.Draw(pic)
        try:
            font = ImageFont.truetype("/System/Library/Fonts/SFNSMono.ttf", 11)
        except Exception:
            font = ImageFont.load_default()
        for label, (x, y, w, h) in marks:
            p0 = shot.to_pixels(x, y)
            p1 = shot.to_pixels(x + w, y + h)
            if p1[0] < 0 or p1[1] < 0 or p0[0] > pic.width or p0[1] > pic.height:
                continue
            d.rectangle([p0, p1], outline=(230, 30, 120), width=1)
            tw = d.textlength(label, font=font)
            d.rectangle([p0[0], p0[1], p0[0] + tw + 3, p0[1] + 12], fill=(230, 30, 120))
            d.text((p0[0] + 1.5, p0[1]), label, fill=(255, 255, 255), font=font)
    if grid:
        d = ImageDraw.Draw(pic)
        for gx in range(0, pic.width, 100):
            d.line([(gx, 0), (gx, pic.height)], fill=(0, 160, 255), width=1)
            d.text((gx + 2, 2), str(gx), fill=(0, 120, 255))
        for gy in range(0, pic.height, 100):
            d.line([(0, gy), (pic.width, gy)], fill=(0, 160, 255), width=1)
            d.text((2, gy + 2), str(gy), fill=(0, 120, 255))
    os.makedirs(SHOT_DIR, exist_ok=True)
    path = os.path.join(SHOT_DIR, f"shot{n}.jpg")
    pic.save(path, "JPEG", quality=quality)
    shot.path = path
    return shot


def ocr(img, frame):
    """[(text, (x, y, w, h) in screen points, confidence)] recognised in a window picture, on-device."""
    import Vision
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)  # accurate
    req.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None)
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise RuntimeError(f"text recognition failed ({err})")
    out = []
    fx, fy, fw, fh = frame
    for obs in req.results() or []:
        cand = obs.topCandidates_(1)
        if not cand:
            continue
        c = cand[0]
        bb = obs.boundingBox()  # normalised, bottom-left origin
        x = fx + bb.origin.x * fw
        y = fy + (1 - bb.origin.y - bb.size.height) * fh
        out.append((str(c.string()), (x, y, bb.size.width * fw, bb.size.height * fh), float(c.confidence())))
    return out
