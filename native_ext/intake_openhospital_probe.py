"""Read only the fully displayed synthetic tax credential in the active editor.

Build with javac --release 17 -g:none TaxField.java. This observer never
accepts actions, direct record identifiers or business data as input.
"""

import base64
import hashlib
import zipfile
import zlib
from pathlib import Path

from pilot.runner import EpisodeError

SOURCE = r"""
import java.awt.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Base64;
import javax.swing.*;

public final class TaxField {
    public static void premain(String dir) {
        Path path = Path.of(dir);
        SwingUtilities.invokeLater(() -> new Timer(100, e -> {
            try {
                if (!Files.deleteIfExists(path.resolve("credential.request"))) return;
                StringBuilder out = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing()) continue;
                    if (!w.getClass().getName().equals("org.isf.patient.gui.PatientInsertExtended")) continue;
                    visit(w, w, out);
                }
                Path tmp = path.resolve("credential.pending");
                Files.writeString(tmp, out, StandardCharsets.US_ASCII);
                Files.move(tmp, path.resolve("credential.response"), StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception ignored) { /* Closing or unstable frame, no partial response. */ }
        }).start());
    }

    static boolean visible(Window w, JComponent c, String text) {
        if (!c.isShowing() || text==null || text.startsWith("<html>")) return false;
        Rectangle r=c.getVisibleRect();
        if(r.width<=0 || r.height<=0 || r.x!=0 || r.y!=0) return false;
        Insets b=c.getInsets();
        int width=c.getFontMetrics(c.getFont()).stringWidth(text);
        if(width<=0 || width+b.left+b.right>r.width) return false;
        for (int x : new int[]{b.left+1, b.left+width/2, b.left+width-1}) {
            Point pos=SwingUtilities.convertPoint(c,x,r.height/2,w);
            Component onTop=SwingUtilities.getDeepestComponentAt(w,pos.x,pos.y);
            if (onTop==null || !(onTop==c || SwingUtilities.isDescendingFrom(onTop,c))) return false;
        }
        return true;
    }

    static void visit(Window w, Component c, StringBuilder out) {
        if(!c.isShowing()) return;
        if(c instanceof JLabel label && label.getText()!=null && "Tax Number ID".equals(label.getText().strip())) {
            if(!visible(w,label,label.getText())) {
                out.append("label\n");
                return;
            }
            if(!w.isActive()) {
                // Only the visible static label. No document contents from an inactive window.
                Point p=SwingUtilities.convertPoint(label,label.getWidth()/2,label.getHeight()/2,w);
                out.append("focus ").append(p.x).append(' ').append(p.y).append('\n');
                return;
            }
            Container row=label.getParent().getParent();
            if (!(row.getLayout() instanceof BorderLayout layout)) { out.append("row\n"); return; }
            Component side=layout.getLayoutComponent(BorderLayout.EAST);
            if(!(side instanceof Container panel)) { out.append("column\n"); return; }
            int count=0;
            for(Component f:panel.getComponents()) {
                if (f instanceof JTextField field && !(f instanceof JPasswordField)) {
                    count++;
                    if (!field.isEnabled()) out.append("disabled");
                    else if (field.getScrollOffset()!=0) out.append("offset");
                    else if (!field.isShowing() || !visible(w,field,field.getText())) out.append("occluded");
                    else if (!field.getText().matches("TX[0-9]{7}")) out.append("format");
                    else out.append(field.getText());
                    out.append('\n');
                }
            }
            if(count==0) out.append("absent\n");
        }
        if(c instanceof Container panel)
            for(Component f:panel.getComponents()) visit(w,f,out);
    }
}
"""

CLASS_SHA = "f65b15e85c79899488b5c69ea3fc1becc0053267fa39f5bb45ed77bc68ae035f"
SOURCE_SHA = "2c4dbc1230a6c6ddd06e9fc1c76f6759168fac6e56012eb05a339010665dd75b"
_CODE = (
    "eNqdWAl4VNUV/i+ZmTuZuSFhwgADCgFRk0lCWCRKgtQQgo5mK4kJgVp4zLwkTybz4rzJQi1trXRfbKvVJmltoVq6aNtQHCMK"
    "hS60tba1+77X1rZ237RF6TnvjXGSTGK/8n15791z/3vuOf9Z7h0efe7EKQBXijof5iFPwqXghkeg6EZtUKuKa4meqpZ9N+rR"
    "lIBns5EwUlsE8krLOiS8U0BtqaSR6PHDB7+EUijAfIGAPZ8wzKpuI65XtWqpXoF5ZrdAbWnj9LW1u2eKyhpnaqgNkMFFCgsQ"
    "IFOSAwmBcGkuXFmWvh0DiYS2L67X+rAQQYlFCouxRGApQ4arrCGDN+Xn9SkjbqQM3RLwG4lBc7/eqKX0pMDi0lz6yjp8WIpl"
    "EhcoXIjlAouyNV5bb/b1mwk9QfTlG1Zbr8lim8FdXpQwp72pvvgWHyRWKVyE1QI+K6UlU1anwWQFc/BUtou3vEThUpQKzO/R"
    "Ux2GZZAxO+wwLSrNOK4NpapYREvJ0HyEUS5RoVCJNc+HZgpEwD1kxHhXEWH0WoV1DPX06kZPb4pFGxQuY5EY5lG1wuX26AAb"
    "tEmhBrXkJxkUSVh6ihgszrbFEdYy9kqFLXiJgCTsdpPZWZCNZJGNq1PYinrHSRY26URBlBRfWjoNPW11BkhKGrBd4mqFaxAR"
    "WJgLRIG2bGY7He9zck6MXIdGiSaFZva5cJpbAq643p1iVKvCSxniTjJtnHBtCu24XkBFzcSgnky1mgb7vDnLiclEqY1Eckmz"
    "/LNXUzw7sUFiJ5EzdYYnqnnX3Qovww3kD5G3Tdf7dSs1qa+Otq+YZfuyXGJWuEdhLzQqe8PapltRPREjarYnzT6B8py6cjpC"
    "2RvlgollJ+HkvER3Rj5ZQ43aPj3ug45eBQM3OlnTrg+TCwtLy2bGyou4QEG7NlzSPNC3T0+WRLZxfSUUTF7t5mD3s+QmhSQo"
    "ch79pgEtbk2LvNP2bHsHMCgxpDCMAwJe0rzd0ONkvxx0Ck9gS5b/nUYiZg45zs9sBLW5CtqLm8mMuO2oDwfxKolXK7wGt1Db"
    "mQ7fOmDEY9yQPFp/P8VAoLJ01s45cx1F8lYcknidwuu5XxVOs5scNKy6aMoY1JnzNyq8CW8mIXGeqQ9qXhGeeqvC23iKC/4a"
    "u0V4cRuZ1W1GB6wSduOd7MO7BC4ojcxlz0HcwcB3M7B+LqCOuxTegxFnz1YtaTfWKQ2vnupaMxI2fAx3Sbx3applZnnyboX3"
    "4wOOrkbtgDlAupZm63KETVpC6yF9EkcoQyYnt5pJMsqBeHEP1X/SHPJ58SH6atAsqvvD+LDCR/BRMmByh6zzoDRXsuWqGC/u"
    "o1SLmvGBvoSPDf+4wifwScpxUjsJs/iEKtudS4HEsennEpePncQSx6edgte2apY1RN7Z8z6MI63wIKcKnWAN9qkX8+IhSomY"
    "Ydkjxjys8AgnQyHZ1BZNmvF4S3c3NUYvTlFKmPY345bxo9eLz9B6MxqND8RY2+fo2GvfuXtt5aYbbr78INfmWYUv8Gko+7RU"
    "tFe3vPiSnVpJGnvxZZrQ9lnknI+r8ysKX8XXqLS5HonaulmqMWd7ypFpfL35Op1J2bS0G316MgCBbyp8C98mTzUqEjPRqifZ"
    "Kp3qcONc1xDeWh+kbavq7HWNhpXSnTx9HN/lW9f3BC4qjbwImu8bj+MHCj/kW5rbvit48WPKsWhSj9ECQ4uvSVJDo27Pt7Gf"
    "KvwMPye6krplxgf1aXk31z3Lh1/iVxJPKPwav6GzfCpkOz0o5+bH9Lie0iPdDcNkovXCNWkaCbu4zPO49/xO4fd4igJudxQO"
    "jmU38t0zYsboZXwv/ZPCn/EXpwnVxyk9s24Wthu2kPB/w98l/qHwT270hdPmnYOjWevTvXhaoMxM9qwxrO41/Rpd9xKpNT0D"
    "xppW55vP9GSqYZg4t/Pz31P57XeOvnycw7MSzymcp0sQVk76He3VkpTvxK6WiGnJWL0zJgu817ftqWurj9BdZGnjDHwGVyvF"
    "PIElU2lsoU1b+jkXKC7CpYRbUAL4h5JGSneiKDCUk/tsnmiDNk6ORFSvnX3/3Y2z7Z07U7yCfgwUT0lAi2rM0qXwzXCk3uw/"
    "4CjLF0oUSDFfiUJRJFAyFTdJ3iSe3K1rb2mK1O9pauloEFjV+GIranmLgBLFrL9oR0NrY119w56GnZG29kjz1UxkUIlFYjH1"
    "7D6Ti6NrDganyqZzlLVpTo6kCD1fQ3YoGoajesYrV70Zo71lf1Lvo9NplhtoBzV88jC6v0nrb+e+K8UK+jW1OyLFSlqSs/OT"
    "03Gtb19MW53RvXrdrBXaMRO8VmDDHIRMb1INg/YFr0OKSzNnSm6IFGVUTzPrnQzYapopup9p/XQ37zVjVhE8hR5RSU1erFFi"
    "lbioSJBRK0rnNoCWrOclG5RYLS6m0UafqBaXS3GFEptEDWXOC/Q6v/HorGfPaVetm/q6maSLnr8ve/RYdkwyixwjr6Gso164"
    "utE09w/057jfzbaw/UC//v9NOlvOvbZs5my9Fo+3Ub8gplUkQceJ3Rd1S4orBS7+n9yTgn62LZ8bSge1A6bfjwPUvvmfhxqk"
    "m59iKY0WgBsm4A4/CDFuA/LFMnFBZnoFLeJlxeG8k5ATyG8sP4FCYALFDtjLV3EHLFaRVkWyJ8rTCI2gqOIsVEVgRRorR+DO"
    "u4+kFzdXHkfZ3VhCr6q7sYBe60fho9fG5yFX1LjK6bU5jasq0thW7Q66CR90h1zHce1efrbsZSX3MN7ziK8rz55x7W3pctlf"
    "Qbc7TgN3ZrDXFWup8YQ8p6plXrU36A3KI2gIeYLeNdX55cF8NsQdD09gR40vHPIdRwc/uiawq8Yf8p9FIOQvvxfz6TmBl4/y"
    "noe84uj5E677yFEhLqRnOXwLxTmUSITFs6iUuE6I57BWiuX8vkpIdEpEn4Z4mnj38v3I4WveLrgwn7Q8QP7uG4VrvPwM9BFh"
    "lZ+G3lyZRs9Z0RPYzx9p9KXRPyJ2hit5OIHUKPwVgVek8crO8XAarx3FFTzzBnecnm/JOOSqCLydEExERxrvKCpJ43YedPHA"
    "R4POcULfmcZoDVGXxvuYpzM4PIKCkOc0Dte4j/IuH7R3CbkD96Zx1IGMZSBjNdKGfMyGEL8hmcb9Nfmh/FPVvrxqf9Af9B3B"
    "naH8oH99jQqpMxgfwS0hdRrjNQU8/NQokkRoqCCNB0ZRUBGYYE1HKQokOTHCkpOOZBtLPj2CBeFQAX+etkmg+TPO/GpbGPhs"
    "Gp+3xV90xAUVtpwHFY7Ph/wUPyPopbyrCDzKE+W2Q+uI9jGm/X5m41S1O6/aE/QE3UewOOQKetbXyHBIVkzgsUMeUvDk+GT8"
    "b0ex9xw2Sui157BSYuwcpMThc1hKYbe/x85TnSmJW0kgcZCQJCOIPRwTUpQIqsFnsckWjC8I5i/KfwYeypfz8PP/BWYWAucR"
    "YoWTisYya89j6RRckY9b9GQRu+waL34Yj3cVxcIn8A3Q74jvpPF9u4gJTM05A36KiljS+45w4EcP4SfzqNR/wbn5MA52PYgn"
    "mybw2+bKU9WuPK7MoOsINlYG3es5LdL4wyg8R7GcP/+Yxl8D/6KktUX+EM3b3LmJu0fDgWds1c2VFcfwn7yTQkyIvM7KcLGQ"
    "ttx9UuR35R0T/rYu1zGxoG1CLKRQuprG7V40n37ILqEmdJv9dmJQDW/heQTgkfBJcQlzI0qZmHNYTLQE/g1ps1mNeQ4CxPoS"
    "qkERptWL6H0Z8kS5qKA//qoS6+ivluZ8tMNmsUVchdB/ATI+DBM="
)


def install(session: Path):
    bytecode = zlib.decompress(base64.b64decode(_CODE, validate=True))
    if (
        hashlib.sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or hashlib.sha256(bytecode).hexdigest() != CLASS_SHA
        or bytecode[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("intake_observer_pin")
    output = session / "intake-field.jar"
    with zipfile.ZipFile(output, "x") as archive:
        for name, payload in (
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nPremain-Class: TaxField\r\n\r\n"),
            ("TaxField.class", bytecode),
        ):
            archive.writestr(zipfile.ZipInfo(name), payload)
    output.chmod(0o600)
    return output
