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
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import javax.swing.AbstractButton;
import javax.swing.JComponent;
import javax.swing.JLabel;
import javax.swing.JPasswordField;
import javax.swing.JTable;
import javax.swing.JTextField;
import javax.swing.SwingUtilities;
import javax.swing.Timer;
import javax.swing.border.TitledBorder;

// Read-only geometry for locating controls in the reference policy.
// This agent accepts no GUI commands and never serializes a password or a model object.
public class SwingView {
    public static void premain(String directory) {
        Path root = Path.of(directory);
        watchStartup(root, Thread.currentThread());
        Path request = Path.of(directory, "swing.request");
        Path response = Path.of(directory, "swing.view");
        Path temporary = Path.of(directory, "swing.tmp");
        SwingUtilities.invokeLater(() -> new Timer(100, event -> {
            try {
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
        if (group.equals("PatientInsert")) {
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
