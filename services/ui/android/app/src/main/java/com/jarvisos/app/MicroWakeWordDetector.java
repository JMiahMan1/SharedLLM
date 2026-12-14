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
 * input/output tensor dtype, shape <i>and quantization parameters</i> at load time
 * so it handles int8 / uint8 / float32 streaming microWakeWord models safely.
 *
 * <p>Supports two streaming model layouts:
 * <ul>
 *   <li>{@code interpreter.getInputTensorCount() == 1} — TFLite Resource Variable
 *   streaming model (ESPHome microWakeWord v2). Calls
 *   {@link org.tensorflow.lite.Interpreter#resetVariableTensors()} on load/reset
 *   and accumulates {@code inputShape[1]} feature frames per inference.</li>
 *   <li>{@code interpreter.getInputTensorCount() > 1} — explicit state-tensor
 *   streaming model. Allocates state buffers for inputs {@code 1..N-1} and copies
 *   outputs {@code 1..N-1} back into the input state buffers via
 *   {@link org.tensorflow.lite.Interpreter#runForMultipleInputsOutputs(Object[],
 *   java.util.Map)}.</li>
 * </ul>
 *
 * <p>Runs a sliding-window probability average, and exposes {@link #isAvailable()}
 * so {@link AssistService} falls back gracefully when the model is unavailable or a
 * custom wake phrase is set.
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
    /** Output tensor dtype: "FLOAT32", "INT8", or "UINT8". */
    private String outputType = "FLOAT32";
    private int[] inputShape;
    private int[] outputShape;
    /** Real input quantization scale / zero-point (from the model). */
    private float inputScale = 1.0f;
    private int inputZeroPoint = 0;
    /** Real output quantization scale / zero-point (from the model). */
    private float outputScale = 1.0f;
    private int outputZeroPoint = 0;

    /** Number of feature frames the model consumes per inference (inputShape[1]). */
    private int stride = 1;
    /** Features per frame (last input dim). */
    private int frameSize = 40;

    /** Streaming input-count mode. */
    private boolean resourceVariableMode;

    /** Pending feature frames awaiting a full stride window (byte quantized). */
    private byte[] windowBuf;
    private int windowCount;

    /** Recent probabilities for the sliding window. */
    private final float[] window = new float[SLIDING_WINDOW_SIZE];
    private int windowPos = 0;
    private int windowCountAvg = 0;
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

    /** Reset the sliding window + hold suppression + TFLite resource variables. */
    public void reset() {
        windowPos = 0;
        windowCountAvg = 0;
        holdFramesRemaining = 0;
        windowCount = 0;
        for (int i = 0; i < window.length; i++) window[i] = 0f;
        if (resourceVariableMode && interpreter != null) {
            try {
                interpreter.resetVariableTensors();
            } catch (Exception e) {
                Log.w(TAG, "resetVariableTensors failed: " + e.getMessage());
            }
        }
    }

    /**
     * Feed one feature frame (40 log-mel values, already computed by the caller from
     * one 10 ms hop) and return true when the wake word is detected.
     *
     * <p>Frames are accumulated into a {@code [1, stride, frameSize]} window. Once a
     * full window is buffered, inference runs and the window slides by one frame.
     */
    public boolean feedFrame(float[] frame) {
        if (!isAvailable() || frame == null) return false;
        if (holdFramesRemaining > 0) {
            holdFramesRemaining--;
            return false;
        }
        int needed = stride * frameSize;
        if (inputShape != null) {
            int n = 1;
            for (int d : inputShape) n *= d;
            needed = n;
            frameSize = inputShape.length > 0 ? inputShape[inputShape.length - 1] : 40;
            stride = inputShape.length >= 2 ? inputShape[1] : 1;
        }
        if (windowBuf == null || windowBuf.length != needed) {
            windowBuf = new byte[needed];
            windowCount = 0;
        }
        if (frame.length != frameSize) {
            // Reshape to what the model expects (pad/truncate).
            float[] f = new float[frameSize];
            System.arraycopy(frame, 0, f, 0, Math.min(frame.length, frameSize));
            frame = f;
        }

        Object input = quantizeInput(frame);
        if (input == null) return false;

        float prob;
        if (resourceVariableMode) {
            // windowBuf holds 'windowCount' frames; add the new one.
            System.arraycopy(((byte[]) input), 0, windowBuf, windowCount * frameSize, frameSize);
            windowCount++;
            if (windowCount < stride) return false; // need a full window
            prob = runInferenceResourceVariable(windowBuf);
            // Slide window down by one frame (keep last stride-1 frames).
            if (stride > 1) {
                System.arraycopy(windowBuf, frameSize, windowBuf, 0, (stride - 1) * frameSize);
                windowCount = stride - 1;
            } else {
                windowCount = 0;
            }
        } else {
            prob = runInferenceExplicitState(input);
        }
        return consider(prob);
    }

    private boolean consider(float prob) {
        // Sliding-window average.
        window[windowPos] = prob;
        windowPos = (windowPos + 1) % SLIDING_WINDOW_SIZE;
        if (windowCountAvg < SLIDING_WINDOW_SIZE) windowCountAvg++;
        float sum = 0f;
        for (int i = 0; i < windowCountAvg; i++) sum += window[i];
        float avg = sum / windowCountAvg;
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

            int inputCount = interpreter.getInputTensorCount();
            int outputCount = interpreter.getOutputTensorCount();
            resourceVariableMode = (inputCount == 1);

            org.tensorflow.lite.Tensor inTensor = interpreter.getInputTensor(0);
            inputType = dataTypeName(inTensor.dataType());
            inputShape = inTensor.shape();
            inputScale = (float) inTensor.quantizationParams().getScale();
            inputZeroPoint = inTensor.quantizationParams().getZeroPoint();

            org.tensorflow.lite.Tensor outTensor = interpreter.getOutputTensor(0);
            outputType = dataTypeName(outTensor.dataType());
            outputShape = outTensor.shape();
            outputScale = outTensor.quantizationParams().getScale();
            outputZeroPoint = outTensor.quantizationParams().getZeroPoint();

            int n = 1;
            for (int d : inputShape) n *= d;
            frameSize = inputShape.length > 0 ? inputShape[inputShape.length - 1] : 40;
            stride = inputShape.length >= 2 ? inputShape[1] : 1;
            windowBuf = new byte[n];
            windowCount = 0;

            if (resourceVariableMode) {
                // Reset the TFLite resource variables (stream/*/states) so a fresh
                // stream starts from a clean state.
                try {
                    interpreter.resetVariableTensors();
                } catch (Exception e) {
                    Log.w(TAG, "resetVariableTensors unavailable: " + e.getMessage());
                }
            }

            available = true;
            Log.i(TAG, "wake model loaded: resourceVariable=" + resourceVariableMode
                    + " input=" + inputType + " scale=" + inputScale + " zp=" + inputZeroPoint
                    + " shape=" + shapeString(inputShape)
                    + " output=" + outputType + " scale=" + outputScale + " zp=" + outputZeroPoint
                    + " shape=" + shapeString(outputShape));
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
        try {
            return features.quantize(frame,
                    "INT8".equals(inputType) ? MicroWakeWordFeatures.Quantization.INT8 :
                            "UINT8".equals(inputType) ? MicroWakeWordFeatures.Quantization.UINT8 :
                            MicroWakeWordFeatures.Quantization.FLOAT32,
                    inputScale, inputZeroPoint);
        } catch (Exception e) {
            Log.w(TAG, "quantize input failed: " + e.getMessage());
            return null;
        }
    }

    /**
     * Resource-variable streaming path: input is a single
     * {@code [1, stride, frameSize]} int8 buffer; states live in resource variables.
     */
    @SuppressWarnings("unchecked")
    private float runInferenceResourceVariable(byte[] input) {
        try {
            int outLen = 1;
            for (int d : outputShape) outLen *= d;
            Object output;
            org.tensorflow.lite.DataType outDt = interpreter.getOutputTensor(0).dataType();
            if (outDt == org.tensorflow.lite.DataType.FLOAT32) {
                output = new float[1][outLen];
            } else {
                output = new byte[1][outLen];
            }
            interpreter.run(input, output);
            return probabilityFromOutput(output);
        } catch (Exception e) {
            Log.w(TAG, "inference (resource variable) failed: " + e.getMessage());
            return 0f;
        }
    }

    /**
     * Explicit state-tensor streaming path: inputs {@code 1..N-1} are state buffers,
     * outputs {@code 1..N-1} are copied back into the input state buffers.
     */
    @SuppressWarnings("unchecked")
    private float runInferenceExplicitState(Object input) {
        try {
            int inputCount = interpreter.getInputTensorCount();
            Object[] inputs = new Object[inputCount];
            inputs[0] = input;
            java.util.Map<Integer, Object> outputs = new java.util.HashMap<>();
            for (int i = 1; i < inputCount; i++) {
                org.tensorflow.lite.Tensor st = interpreter.getInputTensor(i);
                int sz = 1;
                for (int d : st.shape()) sz *= d;
                byte[] state = new byte[sz];
                inputs[i] = state;
                outputs.put(i, state);
            }
            int outLen = 1;
            for (int d : outputShape) outLen *= d;
            Object out0;
            org.tensorflow.lite.DataType outDt = interpreter.getOutputTensor(0).dataType();
            if (outDt == org.tensorflow.lite.DataType.FLOAT32) {
                out0 = new float[1][outLen];
            } else {
                out0 = new byte[1][outLen];
            }
            outputs.put(0, out0);
            interpreter.runForMultipleInputsOutputs(inputs, outputs);
            return probabilityFromOutput(outputs.get(0));
        } catch (Exception e) {
            Log.w(TAG, "inference (explicit state) failed: " + e.getMessage());
            return 0f;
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
            for (int i = 0; i < b[0].length; i++) {
                int raw = b[0][i] & 0xFF;
                probs[i] = (raw - outputZeroPoint) * outputScale;
            }
        } else if (output instanceof byte[]) {
            byte[] b = (byte[]) output;
            probs = new float[b.length];
            for (int i = 0; i < b.length; i++) {
                int raw = b[i] & 0xFF;
                probs[i] = (raw - outputZeroPoint) * outputScale;
            }
        } else if (output instanceof float[]) {
            probs = (float[]) output;
        } else {
            return 0f;
        }
        // Wake probability: index 0 when there is a single output element; index 1
        // (wake class) when there are 2+ elements.
        int idx = (probs.length >= 2) ? 1 : 0;
        float p = probs[idx];
        if (p < 0f) p = 0f;
        if (p > 1f) p = 1f;
        return p;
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
