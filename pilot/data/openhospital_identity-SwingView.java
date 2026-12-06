import java.awt.Component;
import java.awt.Container;
import java.awt.Dialog;
import java.awt.Frame;
import java.awt.Point;
import java.awt.Rectangle;
import java.awt.Window;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Pattern;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import javax.swing.AbstractButton;
import javax.swing.JComponent;
import javax.swing.JLabel;
import javax.swing.JPasswordField;
import javax.swing.JRadioButton;
import javax.swing.JTable;
import javax.swing.JTextField;
import javax.swing.SwingUtilities;
import javax.swing.Timer;
import javax.swing.border.TitledBorder;

// Read-only geometry and on-demand visible profile values for the reference policy.
// This agent accepts no GUI commands and never serializes a password or a model object.
public class SwingView {
    private static final Map<String, String> PROFILE_LABELS = Map.of(
        "First Name *", "firstName", "Second Name *", "secondName", "Birth Date", "birthDate",
        "Address", "address", "City", "city", "Telephone", "telephone"
    );
    private static final Pattern PROFILE_CODE = Pattern.compile("\\(Code: ([0-9]+)\\)$");

    public static void premain(String directory) {
        Path root = Path.of(directory);
        watchStartup(root, Thread.currentThread());
        Path request = Path.of(directory, "swing.request");
        Path response = Path.of(directory, "swing.view");
        Path temporary = Path.of(directory, "swing.tmp");
        SwingUtilities.invokeLater(() -> new Timer(100, event -> {
            try {
                if (Files.deleteIfExists(root.resolve("swing.profile.request"))) {
                    Path pending = root.resolve("swing.profile.tmp");
                    Files.writeString(pending, visibleProfile(), StandardCharsets.US_ASCII);
                    Files.move(pending, root.resolve("swing.profile"),
                            StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
                }
                if (!Files.deleteIfExists(request)) return;
                StringBuilder frame = new StringBuilder();
                for (Window window : Window.getWindows()) {
                    if (window.isShowing()) visit(window, "", frame);
                }
                Files.writeString(temporary, frame, StandardCharsets.US_ASCII);
                Files.move(temporary, response, StandardCopyOption.REPLACE_EXISTING,
                        StandardCopyOption.ATOMIC_MOVE);
            } catch (java.io.IOException failure) {
                // The episode can close while handling the request.
            }
        }).start());
    }

    // Record categories only, independently of whether the Swing event thread can render.
    private static void watchStartup(Path root, Thread launcher) {
        var worker = Executors.newSingleThreadScheduledExecutor(task -> {
            Thread thread = new Thread(task, "OpenHospital startup probe");
            thread.setDaemon(true);
            return thread;
        });
        worker.scheduleWithFixedDelay(() -> {
            try {
                if (!Files.deleteIfExists(root.resolve("swing.diagnose"))) return;
                String main = category(launcher, launcher.getStackTrace());
                String event = "absent";
                for (Map.Entry<Thread, StackTraceElement[]> entry : Thread.getAllStackTraces().entrySet()) {
                    if (entry.getKey().getName().startsWith("AWT-EventQueue-")) {
                        event = category(entry.getKey(), entry.getValue());
                        break;
                    }
                }
                Path temporary = root.resolve("swing.startup.tmp");
                Files.writeString(temporary, main + "\n" + event + "\n", StandardCharsets.US_ASCII);
                Files.move(temporary, root.resolve("swing.startup"), StandardCopyOption.REPLACE_EXISTING,
                        StandardCopyOption.ATOMIC_MOVE);
            } catch (java.io.IOException failure) {
                // The episode can close while handling the request.
            }
        }, 0, 100, TimeUnit.MILLISECONDS);
    }

    private static String category(Thread thread, StackTraceElement[] frames) {
        if (!thread.isAlive()) return "finished";
        for (StackTraceElement frame : frames) {
            String type = frame.getClassName();
            if (type.startsWith("java.util.zip.ZipFile") || type.startsWith("java.util.jar.JarFile")) {
                return "archive classpath I/O";
            }
            if (type.startsWith("org.mariadb.jdbc.") || type.startsWith("com.zaxxer.hikari.")) {
                return "database startup";
            }
            if (type.startsWith("org.apache.logging.log4j.")) return "logging startup";
            if (type.startsWith("jdk.internal.loader.")) return "class loading";
            if (type.startsWith("org.springframework.")) return "Spring initialization";
            if (type.equals("org.isf.menu.gui.Menu") || type.startsWith("org.isf.menu.gui.MainMenu")) {
                return "native startup callback";
            }
        }
        return switch (thread.getState()) {
            case BLOCKED -> "blocked";
            case WAITING, TIMED_WAITING -> "waiting";
            default -> "running";
        };
    }

    private static void visibleChildren(Component component, List<Component> children) {
        if (!component.isShowing() || component.getWidth() <= 0 || component.getHeight() <= 0) return;
        if (component instanceof JComponent widget && widget.getVisibleRect().isEmpty()) return;
        children.add(component);
        if (component instanceof Container container) {
            for (Component child : container.getComponents()) visibleChildren(child, children);
        }
    }

    private static String displayedText(JLabel label, Window editor) {
        for (Container panel = label.getParent(); panel != null && panel != editor; panel = panel.getParent()) {
            List<Component> children = new ArrayList<>();
            visibleChildren(panel, children);
            List<JTextField> fields = children.stream()
                .filter(child -> child instanceof JTextField && !(child instanceof JPasswordField))
                .map(JTextField.class::cast).toList();
            if (fields.size() == 1) return fields.get(0).getText().strip();
            if (fields.size() > 1) return null;
        }
        return null;
    }

    private static String visibleProfile() {
        Window editor = null;
        for (Window window : Window.getWindows()) {
            if (!window.isShowing()
                    || !window.getClass().getName().equals("org.isf.patient.gui.PatientInsertExtended")) continue;
            if (editor != null) return "";
            editor = window;
        }
        if (editor == null) return "";

        List<Component> controls = new ArrayList<>();
        visibleChildren(editor, controls);
        Map<String, String> fields = new TreeMap<>();
        for (Component control : controls) {
            String key = null;
            String value = null;
            if (control instanceof JLabel label && label.getText() != null) {
                key = PROFILE_LABELS.get(label.getText().strip());
                if (key != null) value = displayedText(label, editor);
            } else if (control instanceof JRadioButton button && button.isSelected()) {
                if ("Male".equals(button.getText())) value = "M";
                if ("Female".equals(button.getText())) value = "F";
                if (value != null) key = "sex";
            }
            if (control instanceof JComponent widget && widget.getBorder() instanceof TitledBorder border
                    && border.getTitle() != null) {
                var matched = PROFILE_CODE.matcher(border.getTitle());
                if (matched.find()) {
                    key = "code";
                    value = matched.group(1);
                }
            }
            if (key != null && value != null && fields.putIfAbsent(key, value) != null) return "";
        }
        StringBuilder output = new StringBuilder();
        for (var field : fields.entrySet()) {
            String value = Base64.getEncoder().encodeToString(field.getValue().getBytes(StandardCharsets.UTF_8));
            output.append(field.getKey()).append('\t').append(value).append('\n');
        }
        return output.toString();
    }

    private static void visit(Component component, String group, StringBuilder frame) {
        if (!component.isShowing() || component.getWidth() == 0 || component.getHeight() == 0) return;
        if (component instanceof Window window) {
            group = window.getClass().getSimpleName();
            String title = window instanceof Frame f ? f.getTitle()
                    : window instanceof Dialog d ? d.getTitle() : "";
            emit(frame, group, "window", title, component.getLocationOnScreen(), component.getBounds());
        } else if (component instanceof AbstractButton button && button.isEnabled()) {
            item(frame, group, "button", button.getText(), button);
        } else if (component instanceof JLabel label) {
            item(frame, group, "label", label.getText(), label);
        } else if (component instanceof JPasswordField field) {
            item(frame, group, "password", "", field);
        } else if (component instanceof JTextField field && field.isEnabled() && field.isEditable()) {
            item(frame, group, "field", "", field);
        } else if (component instanceof JTable table) {
            for (int column = 0; column < table.getColumnCount(); column++) {
                String header = table.getColumnName(column);
                if (!(header.equalsIgnoreCase("code") || header.equalsIgnoreCase("id")
                        || header.equalsIgnoreCase("patient code"))) continue;
                Rectangle visible = table.getVisibleRect();
                for (int row = Math.max(0, table.rowAtPoint(visible.getLocation()));
                        row < table.getRowCount(); row++) {
                    Rectangle bounds = table.getCellRect(row, column, true);
                    if (bounds.y >= visible.y + visible.height) break;
                    if (!visible.contains(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)) continue;
                    Object value = table.getValueAt(row, column);
                    if (value instanceof Number || value instanceof String) {
                        Point screen = new Point(bounds.x, bounds.y);
                        SwingUtilities.convertPointToScreen(screen, table);
                        emit(frame, group, "code", value.toString(), screen, bounds);
                    }
                }
            }
        }
        if (component instanceof JComponent swing && swing.getBorder() instanceof TitledBorder title) {
            item(frame, group, "border", title.getTitle(), swing);
        }
        if (component instanceof Container container) {
            for (Component child : container.getComponents()) visit(child, group, frame);
        }
    }

    private static void item(StringBuilder frame, String group, String kind, String text, Component component) {
        Rectangle visible = ((JComponent) component).getVisibleRect();
        if (visible.isEmpty()) return;
        Point screen = new Point(visible.x, visible.y);
        if (group.equals("PatientInsert") || group.equals("PatientInsertExtended")) {
            // The X11 peer can report a stale screen origin for this modal dialog.
            screen = SwingUtilities.convertPoint(component, screen, SwingUtilities.getWindowAncestor(component));
        } else {
            SwingUtilities.convertPointToScreen(screen, component);
        }
        emit(frame, group, kind, text, screen, visible);
    }

    private static void emit(StringBuilder frame, String group, String kind, String text,
            Point position, Rectangle size) {
        String encoded = Base64.getEncoder().encodeToString(
                (text == null ? "" : text).getBytes(StandardCharsets.UTF_8));
        frame.append(group).append('\t').append(kind).append('\t').append(encoded).append('\t')
                .append(position.x).append('\t').append(position.y).append('\t')
                .append(size.width).append('\t').append(size.height).append('\n');
    }
}
