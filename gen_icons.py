"""重新生成托盘 / 窗口图标：把原来的斜置图钉转到竖直，并放大到撑满画布。

原来的 app.ico 里图钉是 -45° 斜放的，斜边虽然顶到了画布四角，但视觉上的“高度”
只有画布的一半多一点，放进任务栏托盘里就比旁边微信、QQ 那些方块图标小一圈。
这里把源图转正、裁掉空白、按“高度撑满”重新排版，再逐尺寸重采样输出多尺寸 ICO。

用法：python gen_icons.py   （会覆盖 app.ico / app_gray.ico）
"""
import math

from PIL import Image, ImageFilter

SRC = {"app.ico": None, "app_gray.ico": None}
SIZES = [16, 20, 24, 32, 36, 40, 48, 64, 96, 128, 256]
MARGIN = 0.0           # 不留边：高度直接顶满画布，才能和旁边的方块图标等高


def pm_resize(im: Image.Image, size) -> Image.Image:
    """在预乘 alpha 空间缩放，避免透明边缘出现红蓝彩边。"""
    pre = im.convert("RGBa")
    pre = pre.resize(size, Image.LANCZOS)
    out = pre.convert("RGBA")
    # 反预乘时 alpha 极小的像素会把颜色噪声放大成彩点，这里统一压成描边底色
    px = out.load()
    for y in range(out.height):
        for x in range(out.width):
            r, g, b, a = px[x, y]
            if 0 < a < 40:
                px[x, y] = (43, 43, 45, a)
    return out


def upright(src: Image.Image, angle: float = 45.0) -> Image.Image:
    """把图钉转到竖直方向，再按内容裁紧。"""
    # 源图边缘有一圈 alpha 不到 10 的“雾”，不剔掉的话裁边会裁到整个画布
    clean = src.copy()
    alpha = clean.getchannel("A").point(lambda v: 0 if v < 24 else v)
    clean.putalpha(alpha)
    # 先放大再旋转，缩回来的时候边缘才干净（直接转 256 的图会有锯齿和噪点）
    big = pm_resize(clean, (1024, 1024))
    rot = big.rotate(angle, resample=Image.BICUBIC, expand=True)
    box = rot.getbbox()
    if box:
        rot = rot.crop(box)
    return rot


def fit(art: Image.Image, size: int) -> Image.Image:
    """等比缩放到画布内（保持长宽比），居中放置。"""
    pad = int(round(size * MARGIN))
    inner = max(1, size - pad * 2)
    w, h = art.size
    k = min(inner / w, inner / h)
    im = pm_resize(art, (max(1, int(round(w * k))), max(1, int(round(h * k)))))
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return canvas


def build(name: str) -> None:
    src = Image.open(name)
    src.size = max(src.info.get("sizes", [(256, 256)]))
    src = src.convert("RGBA")
    art = upright(src)
    frames = [fit(art, s) for s in SIZES]
    frames[-1].save(name, format="ICO",
                    sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
    print(f"{name}: {art.size} -> {SIZES}")


if __name__ == "__main__":
    for n in SRC:
        build(n)
