package org.hzos.shell;

import android.content.Context;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.View;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;

/**
 * Connects the Android input method to the text field focused inside a hosted panel. On stock v71 the
 * panel asks VrShell for its keyboard over the same "keyboard ..." and "osk ..." messages.
 */
final class PanelKeyboard extends View {
    private PanelSession session;
    private String cookie = "";
    private int inputType = InputType.TYPE_CLASS_TEXT;

    PanelKeyboard(Context context) {
        super(context);
        setFocusable(true);
        setFocusableInTouchMode(true);
    }

    /** Handles "keyboard open|reset|close COOKIE [InputType TYPE ...]". */
    void handle(PanelSession source, String command) {
        InputMethodManager input = getContext().getSystemService(InputMethodManager.class);
        String action = PanelWire.argument(command, 1);
        if (action.equals("close")) {
            if (session == source) hide();
        } else if (action.equals("open")) {
            session = source;
            cookie = PanelWire.argument(command, 2);
            inputType = inputType(command);
            requestFocus();
            input.restartInput(this);
            input.showSoftInput(this, 0);
        }
    }

    void hide() {
        if (session == null) return;
        session = null;
        getContext().getSystemService(InputMethodManager.class).hideSoftInputFromWindow(getWindowToken(), 0);
        clearFocus();
    }

    private static int inputType(String command) {
        if (command.contains(" InputType password")) {
            return InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD;
        }
        if (command.contains(" InputType number_default")) return InputType.TYPE_CLASS_NUMBER;
        if (command.contains(" InputType phone_default")) return InputType.TYPE_CLASS_PHONE;
        if (command.contains(" InputType email_default")) {
            return InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS;
        }
        if (command.contains(" InputType text_uri")) {
            return InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI;
        }
        return InputType.TYPE_CLASS_TEXT;
    }

    private void command(String name) {
        if (session != null) session.send(PanelWire.keyboardCommand(cookie, name));
    }

    private void type(CharSequence text) {
        if (session != null && text.length() > 0) session.send(PanelWire.keyboardText(cookie, text.toString()));
    }

    @Override public boolean onCheckIsTextEditor() { return session != null; }

    @Override public InputConnection onCreateInputConnection(EditorInfo info) {
        if (session == null) return null;
        info.inputType = inputType;
        info.imeOptions = EditorInfo.IME_ACTION_DONE | EditorInfo.IME_FLAG_NO_FULLSCREEN;
        return new BaseInputConnection(this, false) {
            private CharSequence composing = "";

            @Override public boolean setComposingText(CharSequence text, int cursor) {
                composing = text;
                if (session != null) session.send(PanelWire.keyboardCompose(cookie, text.toString()));
                return true;
            }

            @Override public boolean commitText(CharSequence text, int cursor) {
                composing = "";
                type(text);
                return true;
            }

            @Override public boolean finishComposingText() {
                if (composing.length() > 0) type(composing);
                composing = "";
                return true;
            }

            @Override public boolean deleteSurroundingText(int before, int after) {
                for (int i = 0; i < before; i++) command("BACKSPACE");
                return true;
            }

            @Override public boolean performEditorAction(int action) {
                finishComposingText();
                command("ACTION_KEY");
                return true;
            }
        };
    }

    @Override public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (session == null) return super.onKeyDown(keyCode, event);
        switch (keyCode) {
            case KeyEvent.KEYCODE_DEL: command("BACKSPACE"); return true;
            case KeyEvent.KEYCODE_ENTER: command("ACTION_KEY"); return true;
            case KeyEvent.KEYCODE_DPAD_LEFT: command("ARROW_LEFT"); return true;
            case KeyEvent.KEYCODE_DPAD_RIGHT: command("ARROW_RIGHT"); return true;
            default: break;
        }
        int character = event.getUnicodeChar();
        if (character == 0 || event.isCtrlPressed()) return super.onKeyDown(keyCode, event);
        type(new String(Character.toChars(character)));
        return true;
    }
}
