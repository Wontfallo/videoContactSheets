from PIL import Image, ImageDraw, ImageFont
import math

def create_banana_image(size, bg_color=None):
    if bg_color:
        img = Image.new("RGBA", size, bg_color)
    else:
        img = Image.new("RGBA", size, (0, 0, 0, 0))
    
    draw = ImageDraw.Draw(img)
    w, h = size
    
    # Banana shape: a yellow crescent
    # Draw an ellipse, then subtract another ellipse? Or draw an arc with wide stroke?
    # Let's draw a thick yellow arc.
    
    # Arc bounding box
    margin = w * 0.2
    bbox = [margin, margin, w - margin, h - margin]
    
    # Yellow banana color
    banana_color = "#FFE135"
    
    # Draw arc
    # start=30, end=150 (bottom curve)
    # width=w*0.15
    
    # Since arc width is limited in quality, let's draw a polygon or chord?
    # Simplest: draw a wide arc.
    
    cx, cy = w/2, h/2
    radius = w * 0.35
    thickness = w * 0.15
    
    # Approximate crescent with two circles
    # Outer circle
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=banana_color)
    
    # Inner circle (cutout) to make crescent
    cutout_radius = radius * 0.8
    # Shift up slightly to create crescent shape
    shift = radius * 0.3
    
    # Masking for cutout
    mask = Image.new("L", size, 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.ellipse([cx - cutout_radius, cy - radius - shift, cx + cutout_radius, cy - radius - shift + 2*cutout_radius], fill=255)
    
    # Actually, let's use a simpler approach: Draw a thick line with round caps?
    # Or just a simple ellipse for the body and a stem.
    
    # Let's draw a simple "U" shape banana.
    draw.arc([margin, margin, w-margin, h-margin], start=30, end=150, fill=banana_color, width=int(thickness))
    
    # Add stem
    # Calculate end point of arc at 150 degrees
    angle = 150
    rad = math.radians(angle)
    # Standard arc bounding box to center conversion is tricky with width.
    # Let's just draw a filled polygon for a stylized banana.
    
    points = [
        (w*0.2, h*0.4), (w*0.5, h*0.8), (w*0.8, h*0.4), # Outer curve
        (w*0.7, h*0.3), (w*0.5, h*0.6), (w*0.3, h*0.3)  # Inner curve
    ]
    # Smooth it? No, polygon is fine for "nano" style (pixel art or low poly?).
    # Let's try a simple crescent using pieslice.
    
    draw.chord([margin, margin, w-margin, h-margin], 30, 150, fill=banana_color, outline=banana_color)
    
    return img

def create_icon():
    size = (256, 256)
    img = create_banana_image(size)
    img.save("icon.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print("Created icon.ico")

def create_splash():
    width, height = 600, 400
    bg_color = "#1f2833" # Theme surface color
    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)
    
    # Draw banana in center
    banana_size = 200
    banana = create_banana_image((banana_size, banana_size))
    
    # Paste banana
    ox = (width - banana_size) // 2
    oy = (height - banana_size) // 2 - 20
    img.paste(banana, (ox, oy), banana)
    
    # Text
    try:
        font = ImageFont.truetype("arial.ttf", 36)
        small_font = ImageFont.truetype("arial.ttf", 16)
    except:
        font = ImageFont.load_default()
        small_font = ImageFont.load_default()
        
    text = "Video Summary Maker"
    
    # Text size calculation (basic)
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    
    draw.text(((width - text_w) // 2, oy + banana_size + 10), text, fill="#66fcf1", font=font)
    
    sub = "Loading..."
    bbox_sub = draw.textbbox((0, 0), sub, font=small_font)
    sub_w = bbox_sub[2] - bbox_sub[0]
    
    draw.text(((width - sub_w) // 2, height - 40), sub, fill="#c5c6c7", font=small_font)
    
    img.save("splash.png")
    print("Created splash.png")

if __name__ == "__main__":
    create_icon()
    create_splash()
