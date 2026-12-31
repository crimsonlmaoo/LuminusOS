package org.hzos.testapps;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.GridLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Locale;
import java.util.TimeZone;

/** Small, permission-free example apps for checking HZOS app discovery and launch. */
public final class DemoActivity extends Activity {
    private static final int BG = Color.rgb(11, 15, 23);
    private static final int PANEL = Color.rgb(23, 29, 41);
    private static final int PANEL_ALT = Color.rgb(29, 37, 51);
    private static final int TEXT = Color.rgb(244, 246, 251);
    private static final int MUTED = Color.rgb(155, 168, 188);
    private static final int OUTLINE = Color.rgb(46, 56, 72);

    private final Handler handler = new Handler(Looper.getMainLooper());
    private LinearLayout content;
    private String kind;
    private int accent;
    private TextView clockText;
    private Runnable clockTicker;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);
        getWindow().getDecorView().setBackgroundColor(BG);
        kind = getPackageName().substring(getPackageName().lastIndexOf('.') + 1);
        accent = accentFor(kind);

        LinearLayout screen = column();
        screen.setBackgroundColor(BG);
        screen.setPadding(dp(20), dp(14), dp(20), dp(18));
        screen.addView(makeHeader(), new LinearLayout.LayoutParams(-1, dp(68)));

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setClipToPadding(false);
        scroll.setPadding(0, dp(8), 0, 0);
        content = column();
        scroll.addView(content, new ScrollView.LayoutParams(-1, -2));
        screen.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1f));
        setContentView(screen);
        showHome();
    }

    @Override public void onDestroy() {
        if (clockTicker != null) handler.removeCallbacks(clockTicker);
        super.onDestroy();
    }

    private View makeHeader() {
        LinearLayout row = row();
        row.setGravity(Gravity.CENTER_VERTICAL);
        ImageView icon = new ImageView(this);
        try { icon.setImageDrawable(getPackageManager().getApplicationIcon(getPackageName())); }
        catch (Exception ignored) { icon.setBackground(shape(accent, 18)); }
        icon.setScaleType(ImageView.ScaleType.FIT_CENTER);
        row.addView(icon, new LinearLayout.LayoutParams(dp(52), dp(52)));
        LinearLayout titles = column();
        titles.setGravity(Gravity.CENTER_VERTICAL);
        titles.setPadding(dp(13), 0, 0, 0);
        titles.addView(text(String.valueOf(getApplicationInfo().loadLabel(getPackageManager())), 20, TEXT, true));
        TextView subtitle = text("HZOS  /  SAMPLE APP", 10, MUTED, true);
        subtitle.setLetterSpacing(0.12f);
        LinearLayout.LayoutParams subParams = new LinearLayout.LayoutParams(-2, -2);
        subParams.topMargin = dp(4);
        titles.addView(subtitle, subParams);
        row.addView(titles, new LinearLayout.LayoutParams(0, -1, 1f));
        return row;
    }

    private void showHome() {
        content.removeAllViews();
        switch (kind) {
            case "calendar": showCalendar(); break;
            case "clock": showClock(); break;
            case "contacts": showContacts(); break;
            case "messaging": showMessages(); break;
            case "phone": showPhone(); break;
            case "notes": showNotes(); break;
            case "files": showFiles(); break;
            case "gallery": showGallery(); break;
            case "music": showMusic(); break;
            case "calculator": showCalculator(); break;
            default: showWelcome(); break;
        }
    }

    private void showWelcome() {
        content.addView(text("Hello from HZOS", 25, TEXT, true));
        content.addView(text("This clean-room sample app is ready to launch.", 15, MUTED, false));
    }

    private void showCalendar() {
        Calendar now = Calendar.getInstance();
        Calendar first = (Calendar) now.clone();
        first.set(Calendar.DAY_OF_MONTH, 1);
        String month = new SimpleDateFormat("MMMM yyyy", Locale.getDefault()).format(now.getTime());
        content.addView(sectionHeading("Your month", "A small calendar for right now"));
        LinearLayout card = cardColumn();
        TextView title = text(month, 21, TEXT, true);
        title.setGravity(Gravity.CENTER);
        card.addView(title, new LinearLayout.LayoutParams(-1, dp(38)));
        GridLayout grid = new GridLayout(this);
        grid.setColumnCount(7);
        grid.setUseDefaultMargins(false);
        String[] weekdays = {"M", "T", "W", "T", "F", "S", "S"};
        for (int i = 0; i < weekdays.length; i++) {
            TextView dayName = text(weekdays[i], 12, MUTED, true);
            dayName.setGravity(Gravity.CENTER);
            addCalendarCell(grid, dayName, i);
        }
        int offset = (first.get(Calendar.DAY_OF_WEEK) + 5) % 7;
        int count = now.getActualMaximum(Calendar.DAY_OF_MONTH);
        for (int index = 0; index < offset + count; index++) {
            TextView day = text(index < offset ? "" : Integer.toString(index - offset + 1), 13,
                    TEXT, index - offset + 1 == now.get(Calendar.DAY_OF_MONTH));
            day.setGravity(Gravity.CENTER);
            if (index >= offset && index - offset + 1 == now.get(Calendar.DAY_OF_MONTH)) {
                day.setBackground(shape(accent, 12));
            }
            addCalendarCell(grid, day, index + 7);
        }
        card.addView(grid);
        content.addView(card);
        addGap(content, 14);
        TextView event = text("TODAY", 11, accent, true);
        event.setLetterSpacing(0.1f);
        content.addView(event);
        LinearLayout eventCard = cardRow();
        TextView dot = text("●", 15, accent, true);
        eventCard.addView(dot, new LinearLayout.LayoutParams(dp(26), -2));
        LinearLayout eventText = column();
        eventText.addView(text("A clear day", 15, TEXT, true));
        eventText.addView(text("No events on your sample calendar", 12, MUTED, false));
        eventCard.addView(eventText);
        content.addView(eventCard);
    }

    private void addCalendarCell(GridLayout grid, TextView view, int index) {
        GridLayout.LayoutParams p = new GridLayout.LayoutParams(
                GridLayout.spec(index / 7), GridLayout.spec(index % 7, 1f));
        p.width = 0;
        p.height = dp(42);
        p.setMargins(dp(2), dp(2), dp(2), dp(2));
        grid.addView(view, p);
    }

    private void showClock() {
        content.addView(sectionHeading("Local time", "A live clock using your device settings"));
        LinearLayout face = cardColumn();
        face.setGravity(Gravity.CENTER);
        face.setPadding(dp(14), dp(30), dp(14), dp(28));
        clockText = text("", 42, TEXT, true);
        clockText.setGravity(Gravity.CENTER);
        face.addView(clockText, new LinearLayout.LayoutParams(-1, -2));
        TextView date = text(new SimpleDateFormat("EEEE, MMMM d", Locale.getDefault()).format(
                Calendar.getInstance().getTime()), 15, MUTED, false);
        date.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams dateP = new LinearLayout.LayoutParams(-1, -2);
        dateP.topMargin = dp(8);
        face.addView(date, dateP);
        content.addView(face);
        addGap(content, 14);
        LinearLayout timezone = cardRow();
        timezone.addView(text("TIME ZONE", 11, MUTED, true), new LinearLayout.LayoutParams(0, -2, 1f));
        timezone.addView(text(TimeZone.getDefault().getDisplayName(false, TimeZone.SHORT), 14, TEXT, true));
        content.addView(timezone);
        clockTicker = new Runnable() {
            @Override public void run() {
                if (clockText != null) {
                    clockText.setText(new SimpleDateFormat("h:mm:ss a", Locale.getDefault())
                            .format(Calendar.getInstance().getTime()));
                    handler.postDelayed(this, 500);
                }
            }
        };
        handler.post(clockTicker);
    }

    private void showContacts() {
        content.addView(sectionHeading("People", "A few contacts to try"));
        EditText search = input("Search contacts");
        content.addView(search);
        LinearLayout list = column();
        LinearLayout.LayoutParams listP = new LinearLayout.LayoutParams(-1, -2);
        listP.topMargin = dp(8);
        content.addView(list, listP);
        String[][] people = {
                {"Maya Chen", "Design · Available", "M"},
                {"Jordan Lee", "Product · In a meeting", "J"},
                {"Sam Rivera", "Support · Available", "S"},
                {"Avery Brooks", "Engineering · Away", "A"},
                {"Taylor Kim", "Operations · Available", "T"}
        };
        for (String[] person : people) {
            LinearLayout item = cardRow();
            TextView avatar = text(person[2], 15, Color.WHITE, true);
            avatar.setGravity(Gravity.CENTER);
            avatar.setBackground(shape(accent, 24));
            item.addView(avatar, new LinearLayout.LayoutParams(dp(42), dp(42)));
            LinearLayout details = column();
            details.setPadding(dp(12), 0, 0, 0);
            details.addView(text(person[0], 15, TEXT, true));
            details.addView(text(person[1], 12, MUTED, false));
            item.addView(details, new LinearLayout.LayoutParams(0, -2, 1f));
            TextView more = text("›", 25, MUTED, false);
            item.addView(more);
            item.setTag(person[0].toLowerCase(Locale.ROOT));
            list.addView(item);
            item.setOnClickListener(v -> toast(person[0] + " · " + person[1]));
        }
        search.addTextChangedListener(new android.text.TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                String query = s.toString().toLowerCase(Locale.ROOT).trim();
                for (int i = 0; i < list.getChildCount(); i++) {
                    View child = list.getChildAt(i);
                    child.setVisibility(String.valueOf(child.getTag()).contains(query) ? View.VISIBLE : View.GONE);
                }
            }
            @Override public void afterTextChanged(android.text.Editable s) { }
        });
    }

    private void showMessages() {
        content.addView(sectionHeading("Messages", "Recent conversations · sample data"));
        String[][] chats = {
                {"Maya Chen", "The new mockups look great!", "2m", "2"},
                {"Design group", "Jordan: See you tomorrow", "18m", ""},
                {"Sam Rivera", "Thanks for the quick help", "Yesterday", ""},
                {"Mom", "Call me when you have a minute", "Mon", "1"}
        };
        for (String[] chat : chats) {
            LinearLayout item = cardRow();
            TextView avatar = text(chat[0].substring(0, 1), 15, Color.WHITE, true);
            avatar.setGravity(Gravity.CENTER);
            avatar.setBackground(shape(accent, 24));
            item.addView(avatar, new LinearLayout.LayoutParams(dp(42), dp(42)));
            LinearLayout copy = column();
            copy.setPadding(dp(12), 0, dp(4), 0);
            copy.addView(text(chat[0], 15, TEXT, true));
            copy.addView(text(chat[1], 12, MUTED, false));
            item.addView(copy, new LinearLayout.LayoutParams(0, -2, 1f));
            LinearLayout end = column();
            end.setGravity(Gravity.CENTER);
            end.addView(text(chat[2], 10, MUTED, false));
            if (!chat[3].isEmpty()) {
                TextView unread = text(chat[3], 10, Color.WHITE, true);
                unread.setGravity(Gravity.CENTER);
                unread.setBackground(shape(accent, 12));
                LinearLayout.LayoutParams badgeP = new LinearLayout.LayoutParams(dp(20), dp(20));
                badgeP.topMargin = dp(5);
                end.addView(unread, badgeP);
            }
            item.addView(end);
            content.addView(item);
            item.setOnClickListener(v -> openConversation(chat[0]));
        }
    }

    private void openConversation(String name) {
        content.removeAllViews();
        TextView back = action("‹   All messages", false);
        content.addView(back);
        back.setOnClickListener(v -> showMessages());
        content.addView(sectionHeading(name, "Sample conversation"));
        addBubble("Hey! How is your day going?", false);
        addBubble("Pretty good. I just tried this HZOS app.", true);
        addBubble("Nice — the sample apps are looking good!", false);
        addGap(content, 12);
        LinearLayout composer = row();
        EditText message = input("Write a message");
        composer.addView(message, new LinearLayout.LayoutParams(0, dp(52), 1f));
        TextView send = action("Send", true);
        LinearLayout.LayoutParams sendP = new LinearLayout.LayoutParams(-2, dp(52));
        sendP.leftMargin = dp(8);
        composer.addView(send, sendP);
        send.setOnClickListener(v -> {
            String value = message.getText().toString().trim();
            if (value.isEmpty()) return;
            addBubble(value, true);
            message.setText("");
        });
        content.addView(composer);
    }

    private void addBubble(String value, boolean outgoing) {
        TextView bubble = text(value, 14, TEXT, false);
        bubble.setPadding(dp(14), dp(11), dp(14), dp(11));
        bubble.setBackground(shape(outgoing ? accent : PANEL_ALT, 16));
        LinearLayout line = row();
        line.setGravity(outgoing ? Gravity.RIGHT : Gravity.LEFT);
        line.addView(bubble, new LinearLayout.LayoutParams(-2, -2));
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.bottomMargin = dp(9);
        content.addView(line, p);
    }

    private void showPhone() {
        content.addView(sectionHeading("Phone", "A keypad demo · no calls are placed"));
        TextView number = text("", 28, TEXT, true);
        number.setGravity(Gravity.CENTER);
        number.setSingleLine(true);
        number.setEllipsize(android.text.TextUtils.TruncateAt.START);
        number.setPadding(dp(12), dp(18), dp(12), dp(18));
        number.setBackground(shape(PANEL, 18));
        content.addView(number, new LinearLayout.LayoutParams(-1, dp(72)));
        addGap(content, 12);
        String[][] keys = {{"1", "2", "3"}, {"4", "5", "6"}, {"7", "8", "9"}, {"*", "0", "#"}};
        for (String[] keyRow : keys) {
            LinearLayout line = row();
            for (String key : keyRow) {
                TextView cell = text(key, 21, TEXT, true);
                cell.setGravity(Gravity.CENTER);
                cell.setBackground(shape(PANEL_ALT, 17));
                LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(54), 1f);
                p.setMargins(dp(4), dp(4), dp(4), dp(4));
                line.addView(cell, p);
                cell.setOnClickListener(v -> number.append(key));
            }
            content.addView(line);
        }
        LinearLayout controls = row();
        TextView call = action("Call", true);
        controls.addView(call, new LinearLayout.LayoutParams(0, dp(50), 1f));
        TextView erase = action("⌫", false);
        LinearLayout.LayoutParams eraseP = new LinearLayout.LayoutParams(dp(58), dp(50));
        eraseP.leftMargin = dp(8);
        controls.addView(erase, eraseP);
        content.addView(controls);
        call.setOnClickListener(v -> toast(number.length() == 0 ? "Enter a number first" : "Demo only · no call placed"));
        erase.setOnClickListener(v -> {
            int length = number.length();
            if (length > 0) number.setText(number.getText().subSequence(0, length - 1));
        });
    }

    private void showNotes() {
        content.addView(sectionHeading("Notes", "Quick thoughts, saved in this screen"));
        EditText draft = input("Write a note…");
        draft.setGravity(Gravity.TOP | Gravity.LEFT);
        draft.setMinLines(3);
        draft.setSingleLine(false);
        content.addView(draft, new LinearLayout.LayoutParams(-1, dp(100)));
        TextView save = action("Save note", true);
        LinearLayout.LayoutParams saveP = new LinearLayout.LayoutParams(-1, dp(48));
        saveP.topMargin = dp(8);
        content.addView(save, saveP);
        LinearLayout notes = column();
        LinearLayout.LayoutParams notesP = new LinearLayout.LayoutParams(-1, -2);
        notesP.topMargin = dp(12);
        content.addView(notes, notesP);
        addNote(notes, "Weekend list", "Market · walk · call Alex", "TODAY");
        addNote(notes, "Ideas", "A little color goes a long way.", "YESTERDAY");
        save.setOnClickListener(v -> {
            String value = draft.getText().toString().trim();
            if (value.isEmpty()) { toast("Write something first"); return; }
            addNote(notes, "New note", value, "JUST NOW");
            draft.setText("");
        });
    }

    private void addNote(LinearLayout notes, String title, String body, String age) {
        LinearLayout note = cardColumn();
        LinearLayout top = row();
        top.addView(text(title, 15, TEXT, true), new LinearLayout.LayoutParams(0, -2, 1f));
        top.addView(text(age, 9, accent, true));
        note.addView(top);
        TextView preview = text(body, 13, MUTED, false);
        preview.setMaxLines(3);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(8);
        note.addView(preview, p);
        notes.addView(note);
    }

    private void showFiles() {
        content.addView(sectionHeading("Browse", "A sample file list · no storage access"));
        LinearLayout summary = cardRow();
        TextView folder = text("▰", 23, accent, true);
        summary.addView(folder, new LinearLayout.LayoutParams(dp(38), -2));
        LinearLayout info = column();
        info.addView(text("On this device", 15, TEXT, true));
        info.addView(text("3 folders  ·  8 items", 12, MUTED, false));
        summary.addView(info);
        content.addView(summary);
        addGap(content, 8);
        String[][] files = {
                {"Downloads", "Folder · 4 items", "▰"},
                {"Pictures", "Folder · 12 items", "▰"},
                {"HZOS notes.txt", "Text document · 2 KB", "TXT"},
                {"Weekend mix.m4a", "Audio · 4.8 MB", "♫"},
                {"Trip plan.pdf", "PDF document · 1.2 MB", "PDF"},
                {"Camera", "Folder · 6 items", "▰"}
        };
        for (String[] file : files) {
            LinearLayout item = cardRow();
            TextView glyph = text(file[2], file[2].length() > 1 ? 10 : 20, accent, true);
            glyph.setGravity(Gravity.CENTER);
            glyph.setBackground(shape(PANEL_ALT, 12));
            item.addView(glyph, new LinearLayout.LayoutParams(dp(42), dp(42)));
            LinearLayout detail = column();
            detail.setPadding(dp(12), 0, 0, 0);
            detail.addView(text(file[0], 14, TEXT, true));
            detail.addView(text(file[1], 11, MUTED, false));
            item.addView(detail, new LinearLayout.LayoutParams(0, -2, 1f));
            item.addView(text("›", 22, MUTED, false));
            content.addView(item);
            item.setOnClickListener(v -> toast(file[0] + " · sample item"));
        }
    }

    private void showGallery() {
        content.addView(sectionHeading("Gallery", "A few little color studies"));
        String[] titles = {"Dawn", "Drift", "Quiet blue", "Afterglow"};
        int[] colors = {Color.rgb(226, 113, 91), Color.rgb(118, 93, 202),
                Color.rgb(54, 146, 181), Color.rgb(214, 151, 75)};
        for (int row = 0; row < 2; row++) {
            LinearLayout line = row();
            for (int col = 0; col < 2; col++) {
                final int i = row * 2 + col;
                LinearLayout tile = column();
                tile.setGravity(Gravity.BOTTOM | Gravity.LEFT);
                tile.setPadding(dp(14), dp(14), dp(14), dp(12));
                tile.setBackground(gradient(colors[i], blend(colors[i], Color.rgb(26, 35, 55)), 18));
                TextView art = text(i % 2 == 0 ? "◒" : "◌", 40, Color.argb(220, 255, 255, 255), true);
                art.setGravity(Gravity.CENTER);
                tile.addView(art, new LinearLayout.LayoutParams(-1, 0, 1f));
                tile.addView(text(titles[i], 13, Color.WHITE, true));
                LinearLayout.LayoutParams tileP = new LinearLayout.LayoutParams(0, dp(142), 1f);
                tileP.setMargins(dp(4), dp(4), dp(4), dp(4));
                line.addView(tile, tileP);
                tile.setOnClickListener(v -> toast(titles[i] + " · sample image"));
            }
            content.addView(line);
        }
        addGap(content, 8);
        content.addView(text("4 items  ·  This is sample artwork, not your photo library.", 12, MUTED, false));
    }

    private void showMusic() {
        content.addView(sectionHeading("Now playing", "A pretend player for layout checks"));
        LinearLayout art = cardColumn();
        art.setGravity(Gravity.CENTER);
        art.setBackground(gradient(blend(accent, Color.WHITE), blend(accent, Color.rgb(30, 39, 61)), 22));
        TextView note = text("♫", 62, Color.WHITE, true);
        note.setGravity(Gravity.CENTER);
        art.addView(note, new LinearLayout.LayoutParams(-1, dp(190)));
        content.addView(art);
        addGap(content, 15);
        content.addView(text("Soft Focus", 20, TEXT, true));
        content.addView(text("HZOS Sample Band", 13, MUTED, false));
        ProgressBar progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        progress.setProgress(34);
        progress.setProgressTintList(android.content.res.ColorStateList.valueOf(accent));
        progress.setProgressBackgroundTintList(android.content.res.ColorStateList.valueOf(OUTLINE));
        LinearLayout.LayoutParams progressP = new LinearLayout.LayoutParams(-1, dp(5));
        progressP.topMargin = dp(18);
        content.addView(progress, progressP);
        LinearLayout time = row();
        time.addView(text("1:08", 10, MUTED, false), new LinearLayout.LayoutParams(0, -2, 1f));
        time.addView(text("3:21", 10, MUTED, false));
        content.addView(time);
        LinearLayout controls = row();
        controls.setGravity(Gravity.CENTER);
        controls.addView(action("‹‹", false), new LinearLayout.LayoutParams(dp(58), dp(52)));
        TextView play = action("Ⅱ", true);
        LinearLayout.LayoutParams playP = new LinearLayout.LayoutParams(dp(68), dp(58));
        playP.setMargins(dp(14), 0, dp(14), 0);
        controls.addView(play, playP);
        controls.addView(action("››", false), new LinearLayout.LayoutParams(dp(58), dp(52)));
        content.addView(controls);
        final boolean[] playing = {true};
        play.setOnClickListener(v -> {
            playing[0] = !playing[0];
            play.setText(playing[0] ? "Ⅱ" : "▶");
            toast(playing[0] ? "Demo playback resumed" : "Demo playback paused");
        });
    }

    private void showCalculator() {
        content.addView(sectionHeading("Calculator", "Basic arithmetic · all on device"));
        TextView display = text("0", 34, TEXT, true);
        display.setGravity(Gravity.RIGHT | Gravity.CENTER_VERTICAL);
        display.setPadding(dp(16), dp(10), dp(16), dp(10));
        display.setBackground(shape(PANEL, 18));
        content.addView(display, new LinearLayout.LayoutParams(-1, dp(82)));
        addGap(content, 12);
        String[][] keys = {{"C", "⌫", "÷", "×"}, {"7", "8", "9", "−"},
                {"4", "5", "6", "+"}, {"1", "2", "3", "="}, {"%", "0", ".", "="}};
        CalcState state = new CalcState(display);
        for (int r = 0; r < keys.length; r++) {
            LinearLayout line = row();
            for (int c = 0; c < keys[r].length; c++) {
                String key = keys[r][c];
                TextView button = text(key, 18, isOperator(key) ? accent : TEXT, true);
                button.setGravity(Gravity.CENTER);
                button.setBackground(shape(PANEL_ALT, 15));
                LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(54), 1f);
                p.setMargins(dp(3), dp(3), dp(3), dp(3));
                line.addView(button, p);
                button.setOnClickListener(v -> state.press(key));
            }
            content.addView(line);
        }
        addGap(content, 5);
        content.addView(text("Tip: tap an operator, then another number.", 11, MUTED, false));
    }

    private final class CalcState {
        final TextView display;
        String entry = "0";
        String operation = "";
        double stored;
        boolean replaceEntry;
        CalcState(TextView display) { this.display = display; }
        void press(String key) {
            if (key.equals("C")) { entry = "0"; operation = ""; stored = 0; replaceEntry = false; }
            else if (key.equals("⌫")) {
                entry = entry.length() <= 1 || (entry.length() == 2 && entry.startsWith("-"))
                        ? "0" : entry.substring(0, entry.length() - 1);
            } else if (key.matches("[0-9]")) {
                if (replaceEntry || entry.equals("0")) entry = key;
                else if (entry.length() < 12) entry += key;
                replaceEntry = false;
            } else if (key.equals(".")) {
                if (replaceEntry) entry = "0";
                if (!entry.contains(".")) entry += ".";
                replaceEntry = false;
            } else if (key.equals("%")) {
                entry = format(Double.parseDouble(entry) / 100d);
                replaceEntry = true;
            } else if (key.equals("=") && !operation.isEmpty()) {
                double result = apply(stored, Double.parseDouble(entry), operation);
                entry = Double.isNaN(result) ? "Error" : format(result);
                operation = "";
                replaceEntry = true;
            } else if (isOperator(key)) {
                stored = Double.parseDouble(entry);
                operation = key;
                replaceEntry = true;
            }
            display.setText(entry);
        }
        double apply(double a, double b, String op) {
            switch (op) {
                case "+": return a + b;
                case "−": return a - b;
                case "×": return a * b;
                case "÷": return b == 0 ? Double.NaN : a / b;
                default: return b;
            }
        }
        String format(double value) {
            if (Double.isNaN(value) || Double.isInfinite(value)) return "Error";
            if (value == Math.rint(value) && Math.abs(value) < 1e12) return Long.toString((long) value);
            return String.format(Locale.US, "%.6f", value).replaceAll("0+$", "").replaceAll("\\.$", "");
        }
    }

    private boolean isOperator(String key) {
        return key.equals("÷") || key.equals("×") || key.equals("−") || key.equals("+");
    }

    private View sectionHeading(String title, String subtitle) {
        LinearLayout wrap = column();
        TextView heading = text(title, 24, TEXT, true);
        wrap.addView(heading);
        TextView sub = text(subtitle, 13, MUTED, false);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(4);
        p.bottomMargin = dp(16);
        wrap.addView(sub, p);
        return wrap;
    }

    private TextView text(String value, float size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextColor(color);
        view.setTextSize(size);
        if (bold) view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setGravity(Gravity.CENTER_VERTICAL);
        return view;
    }

    private EditText input(String hint) {
        EditText view = new EditText(this);
        view.setTextColor(TEXT);
        view.setHintTextColor(MUTED);
        view.setTextSize(14);
        view.setHint(hint);
        view.setSingleLine(true);
        view.setPadding(dp(14), 0, dp(14), 0);
        view.setBackground(shape(PANEL, 14));
        return view;
    }

    private TextView action(String label, boolean primary) {
        TextView view = text(label, 14, primary ? Color.WHITE : TEXT, true);
        view.setGravity(Gravity.CENTER);
        view.setPadding(dp(14), 0, dp(14), 0);
        view.setBackground(shape(primary ? accent : PANEL_ALT, 15));
        return view;
    }

    private LinearLayout column() {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }

    private LinearLayout row() {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.HORIZONTAL);
        view.setGravity(Gravity.CENTER_VERTICAL);
        return view;
    }

    private LinearLayout cardColumn() {
        LinearLayout view = column();
        view.setPadding(dp(15), dp(14), dp(15), dp(14));
        view.setBackground(shape(PANEL, 18));
        return view;
    }

    private LinearLayout cardRow() {
        LinearLayout view = row();
        view.setPadding(dp(12), dp(11), dp(12), dp(11));
        view.setBackground(shape(PANEL, 16));
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.bottomMargin = dp(8);
        view.setLayoutParams(p);
        return view;
    }

    private GradientDrawable shape(int color, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(dp(radius));
        return drawable;
    }

    private GradientDrawable gradient(int start, int end, int radius) {
        GradientDrawable drawable = new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[] {start, end});
        drawable.setCornerRadius(dp(radius));
        return drawable;
    }

    private int blend(int color, int with) {
        return Color.rgb((Color.red(color) + Color.red(with)) / 2,
                (Color.green(color) + Color.green(with)) / 2,
                (Color.blue(color) + Color.blue(with)) / 2);
    }

    private void addGap(LinearLayout parent, int height) {
        parent.addView(new View(this), new LinearLayout.LayoutParams(1, dp(height)));
    }

    private int dp(float value) { return (int) (value * getResources().getDisplayMetrics().density + 0.5f); }

    private int accentFor(String app) {
        switch (app) {
            case "calendar": return Color.rgb(112, 93, 235);
            case "clock": return Color.rgb(57, 135, 245);
            case "contacts": return Color.rgb(25, 177, 135);
            case "messaging": return Color.rgb(218, 82, 134);
            case "phone": return Color.rgb(36, 173, 118);
            case "notes": return Color.rgb(231, 162, 54);
            case "files": return Color.rgb(151, 99, 218);
            case "gallery": return Color.rgb(232, 95, 74);
            case "music": return Color.rgb(42, 160, 197);
            default: return Color.rgb(91, 121, 161);
        }
    }

    private void toast(String message) {
        android.widget.Toast.makeText(this, message, android.widget.Toast.LENGTH_SHORT).show();
    }
}
