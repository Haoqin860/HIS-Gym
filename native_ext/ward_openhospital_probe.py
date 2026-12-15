"""Passive reference-only Swing table observer. Rebuild with JDK 21
javac --release 17 -proc:none -g:none WardCells.java. The portable JRE
requires only the embedded, hash-checked Java 17 class.
"""

import base64
import zipfile
import zlib
from hashlib import sha256
from pathlib import Path

from pilot.runner import EpisodeError

SOURCE = r"""
import java.awt.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Base64;
import javax.swing.*;
import javax.swing.table.*;

public final class WardCells {
    public static void premain(String directory) {
        Path root = Path.of(directory);
        SwingUtilities.invokeLater(() -> new Timer(85, event -> {
            try {
                if (!Files.deleteIfExists(root.resolve("ward.request"))) return;
                StringBuilder packet = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    String name = w.getClass().getSimpleName();
                    if (!w.isShowing() || !w.isActive() ||
                        !name.matches("AdmittedPatientBrowser|Admission(Browser|History|List)|PatientHistory")) continue;
                    walk(w, w, new int[1], packet);
                }
                Path temp = root.resolve("ward.tmp");
                Files.writeString(temp, packet, StandardCharsets.US_ASCII);
                Files.move(temp, root.resolve("ward.response"),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception closing) { /* No packet for an unstable frame. */ }
        }).start());
    }

    static void walk(Window w, Component c, int[] next, StringBuilder packet) {
        if (!c.isShowing() || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JTable t) {
            int id = ++next[0];
            JTableHeader header = t.getTableHeader();
            if (header == null || !header.isShowing() || t.isEditing()) return;
            Rectangle viewport = t.getVisibleRect();
            if (viewport.isEmpty()) return;
            for (int j = 0; j < t.getColumnCount(); j++) {
                Rectangle top = header.getHeaderRect(j);
                if (!header.getVisibleRect().contains(top)) continue;
                TableColumn col = header.getColumnModel().getColumn(j);
                TableCellRenderer r = col.getHeaderRenderer();
                if (r == null) r = header.getDefaultRenderer();
                String label = text(r.getTableCellRendererComponent(t,col.getHeaderValue(),false,false,-1,j),top);
                if (label == null || !label.toLowerCase(java.util.Locale.ROOT)
                    .matches(".*(code|id|no\\.?|n°|number|ward|adm|disch|date|status|prog|inpatient).*")) continue;
                for (int i = Math.max(0,t.rowAtPoint(viewport.getLocation())); i < t.getRowCount(); i++) {
                    Rectangle cell = t.getCellRect(i,j,false);
                    if (cell.y >= viewport.y + viewport.height) break;
                    if (!viewport.contains(cell)) continue;
                    String value = text(t.prepareRenderer(t.getCellRenderer(i,j),i,j),cell);
                    if (value == null) continue;
                    Point p = SwingUtilities.convertPoint(t,cell.x+cell.width/2,cell.y+cell.height/2,w);
                    packet.append(w.getClass().getSimpleName()).append('\t').append(id).append('\t')
                          .append(i).append('\t').append(b64(label)).append('\t').append(b64(value))
                          .append('\t').append(p.x).append('\t').append(p.y).append('\n');
                }
            }
        } else if (c instanceof Container parent) {
            for (Component child : parent.getComponents()) walk(w,child,next,packet);
        }
    }

    static String text(Component component, Rectangle box) {
        if (!(component instanceof JLabel l) || l.getText() == null || l.getIcon() != null) return null;
        String s = l.getText();
        if (s.stripLeading().startsWith("<")) return null;
        FontMetrics metrics = l.getFontMetrics(l.getFont());
        Insets in = l.getInsets();
        return metrics.stringWidth(s) + in.left + in.right <= box.width
            && metrics.getHeight() <= box.height ? s : null;
    }

    static String b64(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }
}
"""

CLASS_SHA = "8806caf959ea172fc11809eb6ef5fadfaf7c7076637909e4f35c80d3c29f75fe"
SOURCE_SHA = "eb12d2639710f1fd28723362f9bc96fc5527be435dd93ca04648b6126da44259"
_CODE = (
    b"eNqdWAl4E9e1/o8l+Ury9YIdQwRkI4TIBuNCiEltsmDHBKUyptjYAaeFwR7jAUmjSGMbUndP33vdl3RzuqQhbeneQFLFISVNupBu"
    b"r4++133f96b7DqHnzEiObMsO3/P3eWbuvWe7Z/nPvfr8kyceAXAtPT+MMvgU/BoBlBNqDhhjRnPCSO1v7t53wBx0COWbrJTlXEfw"
    b"RRv6FIIziHqcjJXaX4EwKhS0RiWqCLXuesqym4ethNm83XBGCGX2MKEtGp/N2zYwd6ohPldCWy0bXKOxCLVsSmY0RWiMlqJrKJK3"
    b"YzSVMvYlzLYwLkC9wmKNJbiQsFRIDjVnxy1RKs+djpWwHMvMEiqs1Jh90IwbjpkhLImWktfQF8ZSLFNYrnERLi7s2Rh3mjvsZNpO"
    b"mSl2XcjK9ozYIt713m7huVTjMqwgBPebTr81JK7hpZgsrdS4QpZCvLTVtPaPOApX5kUXjL25V/SHsQoNGo1YTahiandyq2kMicUr"
    b"op4LCiyOLOYZPRp2R5MYv5Zw8cKUougZGutki7ybziH2UWq/zF6lsQFXe+r7rKzFLDvcfFmcV+86Q6bYcW4ENuIahWdqtM701zQJ"
    b"QbGGZNo5LPI3aVwrzhD5HXZiNJnqsEdTjlh+vcYN2EyodP0kZnqal0Rj86huwlWi/0aNTmxh3w/aKcewUtmnwjuTQ0LVhK0aMdxc"
    b"bEKXPWQmCKtKeth1WxFdWwXi6FLYptGN7RyXp2fxYu9NSCBjT6OHt7YDPQq9GjvRR7hoQWrCoiKPpfgp6XLlApsxE4kCoevFWzR2"
    b"iZ5alnOjOWyMJpzCulgyoHErnuM5zFPTZyRGObAXRIur0kMWds8e7FUwNPZhkHD5eRjBOyxke/F0UcndEI3PLZe2ucp3744VJ8u0"
    b"BN6miWGF/RojsDge/UZmSHRxrvgd8xCr2BQtxVcyjeZCWwgHkVBIaqRgF6B0lMGnOW4PGlIE/h3d3b3s4vjsJTZN4TaNDASkHDtu"
    b"j/PWjawpCTmXuoTyIEYJW9c2Rgc52SasoYmUfeva6ydSn7xvIjWa3GdmJsZ5txPGUHJiyMoOjkwMMQZOZB3DGc1OpDP2/gkrlTYY"
    b"JVNOw9pGMWdc4xAOc+UmDWdwRNCzvgTESzltxPM0JvB8Np1DKDY6ls0pWVsMF9ttyw3BKrxQ40V4MSGcscc3O+48oS46m1SA86W4"
    b"Q+FlGv+B/+TUe0p5l9t3fEnjECEQ5XDHRPDLNV4huCJW7LDH86CyCq/SeDVe4817uSWQEmG+3SVBJcQ7ep3G6/EGArEHKCYzb9R4"
    b"k8yUj7j4LYLfovFWTBKqpwUXcrkhGoudb+2twts03o53sJx0xkwbGfMpOddGz0vIPAkvZt+t8S53I4dkdETjXhkFxqU/Set8j8Z7"
    b"cZSgGTjHzEwhHqUrIRYrNVsiymV4v8YH8EGvGXYkjGxWYlycuO4kk34YH1H4qMZ9OMYemLXudYIeK5lOmNuM5By8yWdhGPfjAYWP"
    b"aeTwICP/bIL2USvhNtByI51mpxGaovOeTebyufIfEuEnCMujHQsTflwITwphbCFCE5/QeBSPcR7va9nwVKEvbBHH9FO4W+HThXqY"
    b"9rosvE7h8ZkHFrcZCoSfwuc0Po8veB6dDp7bJxsG5oPL/9b4Ev6HkWvcSBwkdBRlRb+VGrLH20pxDsTm3becM788++ATN/aZiTBO"
    b"4/80viJpoKQVMCLL3Nc0vo5veHOxQcGVC2a1NZl1EfRbGt8Wdp1lnek4tyleDuK7nP2bZP37Gj8QSAsz7mWcbL8lJXAaP9L4MX7i"
    b"adhiS/YvKkYumWoTup9p/By/8HqgTHaZrGYwK312FvUs7jyhK+RXGr/Gb7zTQCyVNZ3iwhAGb5Jpn8DvFH6v8Qf8kfdcSiBDWtb1"
    b"bv60WRKgGbz+jL8o/FXjb1L61bM0cXAT5rAjVP/Q+KeLDhkP4Z7AyjDO4kmFc5p9SDOaWju3J8nbMG+kMyVtJyM53xCfTbIyv9oW"
    b"Ih/5FQU0lZMiXDZ9wh8cMTJsCptspIakKXtjNi2ws3fLnmv4VB+fQ5wnksBTSFOYKjywaT/sSLO6ODo/S8NAe5gqqUpRtaYaWkS4"
    b"cD6jOdqm+9Vrew6VU/BAe4nCVFTHiVOcl71W0szUst/qNS2mJex6Y1A643YzM2xnkibD0NUL3XMkRuYYF1TzZpcvbmUdMyXgQbUU"
    b"4WsdLeWzVTT2NNR8oWH65ZoukmtgwM39IF3CZSJHgrUZ87ZRM+vwRY8u07SCLudCyJhZOzHGaBuNnucVLkxX0CpFV2qKUgNn9EyS"
    b"LfzgmFTxOdh0zNhw5yE2ruiIPmv7uwVGfWFaQ02K1mpqpmcU562HPF7med9ZFxQG5oATi8AykXOVpg1yNwlaWfHOmBmkFkLn5qGk"
    b"5Tjm0Hbv5NPOJ5IsH5VkOptlH0YLM1vZXjtzeEKc2jCRJ89PBokTNOj60kmmJclbNbVJhgd39uzZ3NMRiym6tpBj01vt5kbUnZZI"
    b"ie+u13QD8cWnYjxjOWYh1cZL+qe4iXJG90gAU4OFo3CphB+Iz6e7dDSD1MF9Ip8eWUb1rKmoc84WOuz0YU9MiG6irYpimm6mZxEu"
    b"nUk3XdfT9LzRzb3dXbGOPV3dfSx4RfzpONpERZembSK/Zkfn9vjmjs49nbfEenpj224SF27X9GzawXCWtCV1dy3gu5lzs71TpLSk"
    b"dxT1FjLcDULnoUEzvyt/B0MFFxAf5JLceOeBZL5mVfIOBw92GWn3MKdoN6FsgPPkVmYp2Y150wkjuW/IWJmXvXLdvPXTN5eYC+iq"
    b"BRwyGzw6x9yDXZ+iffmfVEqTKGIQq51beGxAu2073J2MNDerEXsoW4Py6nLihmuSpek59Nwa4hPFJdGFDWCWpLCkNO2hvTxKh+k2"
    b"yijKanJoNH/19tzr/bjTHHd3zlqNYcZbLlBOtmTx6IvFMckzeUZu5axjpFoZt+2Do+m2uaGbj7H3cNr8/y16KhfmbZi72mEkEj2M"
    b"FOxpHUsxzLvHZQFZle9cSq4uV5zXRhU9L/9z0fykfHb2iLGOz4VlkD8Fkt8WucPt5NEiHhG/A40Pgo65BCHqo/788iXMJGx1jb6T"
    b"UFMIxVefQDUwhTqPOChHTY+47Essu5bfZatziEyijl+X+O9BBb8v9x+B/9jqx7Bqkj68+lGsavWv8d261r93oLulPOLPIdqqIuoU"
    b"6iIqhzWTqJC55knmkY/1rcFIMIcWGftaQvUhmWw7Qnsjqj6Uw3WtYWFrj4Rz6LgL5Udps4xvqg89hGeVobUiUpHDs1t1RD8Ol7Jf"
    b"viN+md7t85UJ3XMVIuEpDLVWRipPEUUqj+NADulaJ4cxEYknfMzARtyewwum8JKWqvoqseK/juArEX99VX3Il8MrW6sj1Q/gtZFg"
    b"/nHn3nuE93gkGKnO24a7WY7LkMObvdddkWrRXBOpeVwIXsAELOWd8rgnkNjrieTHnTxonMK7Wxc1Nebwvhw+lMPxGhYwVV+ew8Pe"
    b"V1XhK1I5hUcKBJGa4sGiB/DJaTIefEYG7Lyp/juq6Oi56B0hOvrk24+ijQN2ahIbOGCnWgORQA6fbS2PlD/SonwtwfpgvTqCCyPl"
    b"9cH1raHGSGhN0xS+eEeQBfxccoPoFn6eQN0SnMN6BBWtUViqaJfC/Yrvz6TQxARnUK2w8QzK6AxW8NdZXKqwQ2HPGaxTULzMC6t5"
    b"QZ+RFfUP3H6O8zdcShxTcS7LcmD2Mp+Ry85hGULFC5yvpxQNkMu0DP4Za5LbI7DyhfBWLoNyfh9ofAynJ7G48VGc7lqTw/+eQphf"
    b"Xz3FB7v7ZLytKYdv1n4nh+9NulM898Mcfsr5nsMv2Yl+Xv9tJPAA/rRXnn/fu5qjfC8nPifTv/j7znuhmo7CT/dN+3A5AkvPyAZP"
    b"n0Etu+Cs/HD7hMKfb+ABW8n30byVS+Fzq7lqCmcaj1NZjoI50iIJNWGB7+my9rt0dQ9T7a6anY0n6ALwHfzCHC07lidm4M4Tn+WN"
    b"B/l9b2MdXfwQXVqGKVp5F5fiw7h/14PU2DVFq7c1PdLi97UE6gP1XOntTfWB9ZIpXpZyaZfnaN0kVsp7/SSWR1QdXV2orKoIU/o/"
    b"Hl4j6RPg9DnJija6irY1rTlOz/SdpE1TdF1/E8+3u/OBk3TjLt9x2tKzy3+c4j1T1N3PPus65oJVNe6hHtTgne7b8+E1UDXnGJ3K"
    b"laSOIVlBgxL4s9jghp0TK/x3BM5hI8o8GvY4s3Nimsy/mN82fDRM+/lfvg5Qgv/HeK2W1ypxlsYZOg/R7TSByL8BS/VHGw=="
)


def install(session: Path):
    try:
        code = zlib.decompress(base64.b64decode(_CODE, validate=True))
    except (ValueError, zlib.error):
        raise EpisodeError("ward_oh_observer_encoding") from None
    if (
        sha256(code).hexdigest() != CLASS_SHA
        or sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or code[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("ward_oh_observer_pin")
    jar = session / "ward-cells.jar"
    with zipfile.ZipFile(jar, "x") as archive:
        archive.writestr(
            zipfile.ZipInfo("META-INF/MANIFEST.MF"),
            b"Manifest-Version: 1.0\r\nPremain-Class: WardCells\r\n\r\n",
        )
        archive.writestr(zipfile.ZipInfo("WardCells.class"), code)
    jar.chmod(0o600)
    return jar
