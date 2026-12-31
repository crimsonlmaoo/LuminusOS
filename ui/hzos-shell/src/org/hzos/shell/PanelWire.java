package org.hzos.shell;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Text protocol between a v71 panel service and its host (libpanelappsdk.so).
 *
 * Messages are NUL-terminated UTF-8 strings on an AF_UNIX stream socket. The panel announces itself
 * with "configure 3 ...", then answers every batch the host writes with its queued commands followed
 * by one end marker. No Android classes are used here, so the codec also runs on a desktop JVM.
 * See docs/V71_SHELL_HOST.md for the evidence.
 */
final class PanelWire {
    static final String MAIN_LAYER = "#main";

    /** PanelFlags.GAZE_VALID | PanelFlags.GAZE_INSIDE. */
    static final long FLAGS_INSIDE = 3L;
    /** PanelButton values. */
    static final long BUTTON_TOUCH = 1L << 22;
    static final long BUTTON_BACK = 1L << 5;
    static final long BUTTON_JOYSTICK_MOVE = 1L << 36;

    /** The native reader drops a connection that sends 64 KiB or more at once. */
    static final int MAX_BATCH_BYTES = 0xFFFF;

    private PanelWire() { }

    /** Pointer state for one frame. v grows upwards, as in VrShell's panel space. */
    static String layeredInput(String layer, float u, float v, long buttons, long flags,
            float scrollX, float scrollY) {
        return String.format(Locale.ROOT, "layeredInput %s %f %f %d %d %f %f %f",
                layer, u, v, buttons, flags, scrollX, scrollY, 0f);
    }

    static String deepLink(String source, String uri) {
        return "deepLink " + source + " " + uri.replace(" ", "%20");
    }

    static String keyboardText(String cookie, String text) { return "osk text " + cookie + " " + text; }

    static String keyboardCompose(String cookie, String text) { return "osk compose " + cookie + " " + text; }

    static String keyboardCommand(String cookie, String command) {
        return "osk command " + cookie + " " + command;
    }

    static byte[] encode(List<String> batch) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(256);
        for (String message : batch) {
            byte[] bytes = message.replace("\0", "").getBytes(StandardCharsets.UTF_8);
            if (out.size() + bytes.length + 1 > MAX_BATCH_BYTES) break;
            out.write(bytes, 0, bytes.length);
            out.write(0);
        }
        return out.toByteArray();
    }

    /** True for the message that ends a reply: nop, swap or quitAndHide. */
    static boolean endsReply(String message) {
        return message.equals("nop") || message.equals("swap") || message.equals("quitAndHide");
    }

    /** Second word of a message, for example the layer or keyboard cookie. */
    static String argument(String message, int index) {
        String[] words = message.split(" ", index + 2);
        return index < words.length ? words[index] : "";
    }

    /** Splits the byte stream into messages; a message may span several reads. */
    static final class Reader {
        private final ByteArrayOutputStream partial = new ByteArrayOutputStream();

        List<String> feed(byte[] data, int length) {
            List<String> messages = new ArrayList<>();
            int start = 0;
            for (int i = 0; i < length; i++) {
                if (data[i] != 0) continue;
                partial.write(data, start, i - start);
                if (partial.size() > 0) {
                    messages.add(new String(partial.toByteArray(), StandardCharsets.UTF_8));
                }
                partial.reset();
                start = i + 1;
            }
            partial.write(data, start, length - start);
            return messages;
        }
    }
}
