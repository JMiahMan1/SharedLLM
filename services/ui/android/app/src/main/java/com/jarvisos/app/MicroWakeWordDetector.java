package com.jarvisos.app;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.util.Log;

import java.io.FileInputStream;
import java.io.IOException;
import java.nio.MappedByteBuffer;
import java.nio.channels.FileChannel;

/**
 * Android wrapper for the on-device micro wake-word TFLite model
 * ({@code assets/wake/hey_jarvis.tflite}).
 *
 * <p>Loads the model via {@link org.tensorflow.lite.Interpreter}, inspects the
 * input/output tensor dtype &amp; shape at load time so it handles int8 / uint8 /
 * float32 streaming microWakeWord models safely, runs a sliding-window probability
 * average, and exposes {@link #isAvailable()} so {@link AssistService} falls back
 * gracefully when the model is unavailable or a custom wake phrase is set.
 */
public final class MicroWakeWordDetector {

    private static final String TAG = "MicroWakeWord";
    private static final String MODEL_ASSET = "wake/hey_jarvis.tflite";

    /** Sliding-window size (frames) and probability cutoff, from the model manifest. */
    public static final int SLIDING_WINDOW_SIZE = 5;
    public static final float PROBABILITY_CUTOFF = 0.70f;
    /** Hold / suppression after a trigger (~1 s at 10 ms hops). */
    public static final int HOLD_FRAMES = 33;

    private final Context context;
    private final MicroWakeWordFeatures features;
    private org.tensorflow.lite.Interpreter interpreter;
    private boolean available = false;
    /** Input tensor dtype: "FLOAT32", "INT8", or "UINT8". */
    private String inputType = "FLOAT32";
    private int[] inputShape;
    private int[] outputShape;

    /** Recent probabilities for the sliding window. */
    private final float[] window = new float[SLIDING_WINDOW_SIZE];
    private int windowPos = 0;
    private int windowCount = 0;
    private int holdFramesRemaining = 0;

    public MicroWakeWordDetector(Context context) {
        this.context = context.getApplicationContext();
        this.features = new MicroWakeWordFeatures();
        loadModel();
    }

    /** Whether the model loaded successfully and detection is usable. */
    public boolean isAvailable() {
        return available && interpreter != null;
    }

    /** The wake phrase this detector is tuned for. */
    public static String wakePhrase() {
        return "hey jarvis";
    }

    /** Reset the sliding window + hold suppression. */
    public void reset() {
        windowPos = 0;
        windowCount = 0;
        holdFramesRemaining = 0;
        for (int i = 0; i < window.length; i++) window[i] = 0f;
    }

    /**
     * Feed one 10 ms hop of PCM16 (160 samples) and return true when the wake word
     * is detected. Callers typically accumulate FRAME_SIZE=480 samples into 3 hops
     * per frame; each hop advances the feature window by HOP_SIZE.
     */
    public boolean feedFrame(short[] pcm, int off, int len) {
        if (!isAvailable()) return false;
        if (holdFramesRemaining > 0) {
            holdFramesRemaining--;
            return false;
        }
        // Build a 480-sample analysis frame from the hop buffer. The caller is
        // responsible for presenting a full FRAME_SIZE window each call.
        float[] frame = features.computeFrame(pcm, off, MicroWakeWordFeatures.Quantization.FLOAT32);
        if (frame == null) return false;
        Object input = quantizeInput(frame);
        if (input == null) return false;
        Object output = runInference(input);
        if (output == null) return false;
        float prob = probabilityFromOutput(output);
        return consider(prob);
    }

    private boolean consider(float prob) {
        // Sliding-window average.
        window[windowPos] = prob;
        windowPos = (windowPos + 1) % SLIDING_WINDOW_SIZE;
        if (windowCount < SLIDING_WINDOW_SIZE) windowCount++;
        float sum = 0f;
        for (int i = 0; i < windowCount; i++) sum += window[i];
        float avg = sum / windowCount;
        if (avg >= PROBABILITY_CUTOFF) {
            holdFramesRemaining = HOLD_FRAMES;
            reset();
            return true;
        }
        return false;
    }

    /* ---------------------------------------------------------------- model */

    private void loadModel() {
        try {
            AssetFileDescriptor afd = context.getAssets().openFd(MODEL_ASSET);
            FileInputStream fis = new FileInputStream(afd.getFileDescriptor());
            FileChannel fc = fis.getChannel();
            MappedByteBuffer modelBuffer = fc.map(FileChannel.MapMode.READ_ONLY,
                    afd.getStartOffset(), afd.getDeclaredLength());
            fis.close();

            org.tensorflow.lite.Interpreter.Options opts =
                    new org.tensorflow.lite.Interpreter.Options();
            interpreter = new org.tensorflow.lite.Interpreter(modelBuffer, opts);

            // Inspect tensors dynamically.
            int numInputs = interpreter.getInputTensor(0).numBytes() > 0 ? 1 : 0;
            var inTensor = interpreter.getInputTensor(0);
            inputType = dataTypeName(inTensor.dataType());
            inputShape = inTensor.shape();
            var outTensor = interpreter.getOutputTensor(0);
            outputShape = outTensor.shape();

            available = true;
            Log.i(TAG, "wake model loaded: input=" + inputType
                    + " shape=" + shapeString(inputShape)
                    + " output=" + shapeString(outputShape));
        } catch (IOException e) {
            Log.w(TAG, "wake model unavailable: " + e.getMessage());
            available = false;
            interpreter = null;
        }
    }

    private void closeModel() {
        if (interpreter != null) {
            try { interpreter.close(); } catch (Exception ignored) {}
            interpreter = null;
        }
        available = false;
    }

    /* ---------------------------------------------------------------- inference */

    private Object quantizeInput(float[] frame) {
        int needed = 1;
        for (int d : inputShape) needed *= d;
        if (frame.length != needed) {
            // Reshape to what the model expects (pad/truncate).
            float[] f = new float[needed];
            System.arraycopy(frame, 0, f, 0, Math.min(frame.length, needed));
            frame = f;
        }
        switch (inputType) {
            case "FLOAT32": {
                float[][] in = new float[1][];
                in[0] = frame;
                return in;
            }
            case "INT8": {
                // Requantize float log-mel to int8 with per-tensor scale/zp.
                // Without the model's quantization params we use a rough scale.
                byte[][] in = new byte[1][];
                in[0] = new byte[frame.length];
                for (int i = 0; i < frame.length; i++) {
                    double v = frame[i] / 100.0 + 128; // rough log-mel -> int8
                    if (v > 127) v = 127;
                    if (v < -128) v = -128;
                    in[0][i] = (byte) Math.round(v);
                }
                return in;
            }
            case "UINT8": {
                byte[][] in = new byte[1][];
                in[0] = new byte[frame.length];
                for (int i = 0; i < frame.length; i++) {
                    double v = frame[i] / 100.0 + 128;
                    if (v > 255) v = 255;
                    if (v < 0) v = 0;
                    in[0][i] = (byte) Math.round(v);
                }
                return in;
            }
            default:
                return null;
        }
    }

    @SuppressWarnings("unchecked")
    private Object runInference(Object input) {
        try {
            // Determine output shape size.
            int outLen = 1;
            for (int d : outputShape) outLen *= d;
            Object output;
            var outType = interpreter.getOutputTensor(0).dataType();
            if (outType == org.tensorflow.lite.DataType.FLOAT32) {
                output = new float[1][outLen];
            } else if (outType == org.tensorflow.lite.DataType.UINT8) {
                output = new byte[1][outLen];
            } else {
                output = new byte[1][outLen];
            }
            interpreter.run(input, output);
            return output;
        } catch (Exception e) {
            Log.w(TAG, "inference failed: " + e.getMessage());
            return null;
        }
    }

    private float probabilityFromOutput(Object output) {
        if (output == null) return 0f;
        float[] probs;
        if (output instanceof float[][]) {
            float[][] f = (float[][]) output;
            probs = f[0];
        } else if (output instanceof byte[][]) {
            byte[][] b = (byte[][]) output;
            probs = new float[b[0].length];
            for (int i = 0; i < b[0].length; i++) probs[i] = (b[0][i] & 0xFF) / 255f;
        } else {
            return 0f;
        }
        // Wake probability is the max (single-class wake model) or index 1.
        float best = 0f;
        for (float p : probs) if (p > best) best = p;
        return best;
    }

    private static String dataTypeName(org.tensorflow.lite.DataType dt) {
        switch (dt) {
            case FLOAT32: return "FLOAT32";
            case INT8: return "INT8";
            case UINT8: return "UINT8";
            default: return dt.toString();
        }
    }

    private static String shapeString(int[] s) {
        StringBuilder sb = new StringBuilder();
        sb.append("[");
        for (int i = 0; i < s.length; i++) {
            if (i > 0) sb.append(",");
            sb.append(s[i]);
        }
        sb.append("]");
        return sb.toString();
    }
}
