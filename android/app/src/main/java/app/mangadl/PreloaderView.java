package app.mangadl;

import android.animation.Animator;
import android.animation.AnimatorListenerAdapter;
import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.SweepGradient;
import android.graphics.Typeface;
import android.view.View;
import android.view.animation.LinearInterpolator;

/**
 * The start-up screen: a pulsing logo tile inside a spinning gradient ring, two slow glowing blobs behind it and a
 * status line that cross-fades as the app boots (Python, then the server, then the library). Drawn by hand, so it
 * needs no resources and appears on the very first frame. dismiss() fades it out once the first page is ready.
 */
public class PreloaderView extends View {

    private static final int BG = Color.parseColor("#0F1013");
    private static final int ORANGE = Color.parseColor("#86B4FF");
    private static final int CORAL = Color.parseColor("#5C9AFF");
    private static final int PURPLE = Color.parseColor("#5C9AFF");
    private static final int ERR = Color.parseColor("#E5604F");
    private static final int GLYPH = Color.parseColor("#0B1220");
    private static final int DIM = Color.parseColor("#98A0AE");

    private final float dp;
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint track = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path glyph = new Path();
    private final RectF rect = new RectF();

    private RadialGradient glowA;
    private RadialGradient glowB;
    private LinearGradient tileGradient;
    private SweepGradient ringGradient;
    private float cx;
    private float cy;

    private float t;                     // 0..1, loops every 2.4 s
    private ValueAnimator loop;
    private boolean ended;

    private String status = "Starting Manga DL...";
    private String previous = null;
    private float statusFade = 1f;       // 0 -> the old line is fully shown, 1 -> the new one is
    private boolean error;
    private float exit;                  // 0 -> 1 while dismissing

    public PreloaderView(Context context) {
        super(context);
        dp = context.getResources().getDisplayMetrics().density;
        ring.setStyle(Paint.Style.STROKE);
        ring.setStrokeCap(Paint.Cap.ROUND);
        ring.setStrokeWidth(3.5f * dp);
        track.setStyle(Paint.Style.STROKE);
        track.setStrokeWidth(3.5f * dp);
        track.setColor(Color.argb(30, 255, 255, 255));
        text.setTextAlign(Paint.Align.CENTER);

        // M glyph, in a 108 x 108 box (the same path as the launcher icon).
        glyph.moveTo(30, 74);
        glyph.lineTo(30, 34);
        glyph.lineTo(40, 34);
        glyph.lineTo(54, 56);
        glyph.lineTo(68, 34);
        glyph.lineTo(78, 34);
        glyph.lineTo(78, 74);
        glyph.lineTo(68, 74);
        glyph.lineTo(68, 52);
        glyph.lineTo(54, 74);
        glyph.lineTo(40, 52);
        glyph.lineTo(40, 74);
        glyph.close();

        setClickable(true);              // swallow touches so nothing underneath is tapped while it is up
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        if (ended) return;
        loop = ValueAnimator.ofFloat(0f, 1f);
        loop.setDuration(2400);
        loop.setRepeatCount(ValueAnimator.INFINITE);
        loop.setInterpolator(new LinearInterpolator());
        loop.addUpdateListener(a -> {
            t = (float) a.getAnimatedValue();
            invalidate();
        });
        loop.start();
    }

    @Override
    protected void onDetachedFromWindow() {
        if (loop != null) loop.cancel();
        super.onDetachedFromWindow();
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        cx = w / 2f;
        cy = h * 0.43f;
        float r = Math.max(w, h) * 0.55f;
        glowA = new RadialGradient(0, 0, r, Color.argb(18, 92, 154, 255), Color.TRANSPARENT, Shader.TileMode.CLAMP);
        glowB = new RadialGradient(0, 0, r * 0.9f, Color.argb(12, 92, 154, 255), Color.TRANSPARENT, Shader.TileMode.CLAMP);
        float tile = 92 * dp;
        tileGradient = new LinearGradient(cx - tile / 2, cy - tile / 2, cx + tile / 2, cy + tile / 2,
                new int[]{ORANGE, CORAL, PURPLE}, new float[]{0f, 0.5f, 1f}, Shader.TileMode.CLAMP);
        ringGradient = new SweepGradient(cx, cy, new int[]{Color.TRANSPARENT, ORANGE, CORAL, PURPLE, Color.TRANSPARENT},
                new float[]{0f, 0.15f, 0.5f, 0.85f, 1f});
    }

    /** Changes the line under the logo; the old one fades out while the new one fades in. */
    public void setStatus(String line) {
        if (line == null || line.equals(status) || ended) return;
        previous = status;
        status = line;
        statusFade = 0f;
        ValueAnimator fade = ValueAnimator.ofFloat(0f, 1f);
        fade.setDuration(260);
        fade.addUpdateListener(a -> statusFade = (float) a.getAnimatedValue());
        fade.start();
    }

    /** A boot failure: stop the spinning, show the message in red and let a tap retry. */
    public void setError(String line, Runnable retry) {
        error = true;
        setStatus(line);
        setOnClickListener(v -> {
            error = false;
            setOnClickListener(null);
            setClickable(true);
            setStatus("Starting Manga DL...");
            if (retry != null) retry.run();
        });
    }

    /** Fades the whole screen away (logo shrinks a little), then hides it and runs {@code after}. */
    public void dismiss(Runnable after) {
        if (ended) return;
        ended = true;
        ValueAnimator out = ValueAnimator.ofFloat(0f, 1f);
        out.setDuration(380);
        out.addUpdateListener(a -> {
            exit = (float) a.getAnimatedValue();
            setAlpha(1f - exit);
            invalidate();
        });
        out.addListener(new AnimatorListenerAdapter() {
            @Override
            public void onAnimationEnd(Animator animation) {
                if (loop != null) loop.cancel();
                setVisibility(GONE);
                if (after != null) after.run();
            }
        });
        out.start();
    }

    public boolean isDismissed() {
        return ended;
    }

    @Override
    protected void onDraw(Canvas c) {
        int w = getWidth();
        int h = getHeight();
        c.drawColor(BG);
        if (glowA == null) return;

        double a = t * Math.PI * 2;

        fill.setColor(Color.WHITE);                       // a shader's colours are multiplied by the paint's alpha
        // Two soft blobs drifting in slow circles behind everything.
        fill.setShader(glowA);
        c.save();
        c.translate((float) (w * (0.22 + 0.06 * Math.cos(a))), (float) (h * (0.18 + 0.04 * Math.sin(a))));
        c.drawRect(-w, -h, w, h, fill);
        c.restore();
        fill.setShader(glowB);
        c.save();
        c.translate((float) (w * (0.82 + 0.06 * Math.sin(a))), (float) (h * (0.78 + 0.04 * Math.cos(a))));
        c.drawRect(-w, -h, w, h, fill);
        c.restore();
        fill.setShader(null);

        float pulse = 1f + 0.035f * (float) Math.sin(a);
        float shrink = 1f - 0.12f * exit;
        float tile = 92 * dp * pulse * shrink;

        // Ring: a faint full circle and a gradient arc that keeps turning.
        float rr = 66 * dp * shrink;
        rect.set(cx - rr, cy - rr, cx + rr, cy + rr);
        if (!error) {
            c.drawArc(rect, 0, 360, false, track);
            ring.setShader(ringGradient);
            c.save();
            c.rotate(t * 360f, cx, cy);
            c.drawArc(rect, 0, 300, false, ring);
            c.restore();
            ring.setShader(null);
        } else {
            ring.setColor(ERR);
            c.drawArc(rect, 0, 360, false, ring);
        }

        // Logo tile: flat, no glow.
        fill.setColor(Color.WHITE);
        fill.setShader(tileGradient);
        rect.set(cx - tile / 2, cy - tile / 2, cx + tile / 2, cy + tile / 2);
        c.drawRoundRect(rect, tile * 0.18f, tile * 0.18f, fill);
        fill.setShader(null);

        // The M, 54% of the tile wide.
        float scale = (tile * 0.54f) / 48f;
        c.save();
        c.translate(cx - 54 * scale, cy - 54 * scale);
        c.scale(scale, scale);
        fill.setColor(GLYPH);
        c.drawPath(glyph, fill);
        c.restore();

        // Name + status.
        float base = cy + rr + 46 * dp;
        text.setTypeface(Typeface.create("sans-serif-medium", Typeface.BOLD));
        text.setTextSize(22 * dp);
        text.setColor(Color.argb(255, 233, 235, 240));
        text.setLetterSpacing(0.04f);
        c.drawText("Manga DL", cx, base, text);

        text.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        text.setTextSize(14 * dp);
        text.setLetterSpacing(0f);
        int tone = error ? ERR : DIM;
        if (previous != null && statusFade < 1f) {
            text.setColor(Color.argb((int) (255 * (1f - statusFade)), Color.red(tone), Color.green(tone), Color.blue(tone)));
            c.drawText(previous, cx, base + 30 * dp - 6 * dp * statusFade, text);
        }
        text.setColor(Color.argb((int) (255 * statusFade), Color.red(tone), Color.green(tone), Color.blue(tone)));
        c.drawText(status, cx, base + 30 * dp + 6 * dp * (1f - statusFade), text);

        // A thin shimmer bar near the bottom edge: reads as "still working" even if the ring is off screen.
        if (!error) {
            float bw = Math.min(w * 0.5f, 220 * dp);
            float by = h - 56 * dp;
            float bx = cx - bw / 2;
            fill.setColor(Color.argb(28, 255, 255, 255));
            rect.set(bx, by, bx + bw, by + 4 * dp);
            c.drawRoundRect(rect, 2 * dp, 2 * dp, fill);
            float seg = bw * 0.36f;
            float pos = bx + (bw + seg) * t - seg;
            c.save();
            c.clipRect(rect);
            fill.setColor(Color.WHITE);
            fill.setShader(new LinearGradient(pos, 0, pos + seg, 0, new int[]{Color.TRANSPARENT, CORAL, Color.TRANSPARENT},
                    null, Shader.TileMode.CLAMP));
            c.drawRect(pos, by, pos + seg, by + 4 * dp, fill);
            fill.setShader(null);
            c.restore();
        }
    }
}
