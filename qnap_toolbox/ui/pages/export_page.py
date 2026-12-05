"""Export « Infrastructure-as-Code » : sauvegarde la configuration de tous les conteneurs."""

from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QPlainTextEdit

from ...qnap import export_config
from ...workers import run_async
from .. import style
from ..widgets import Banner, dim_label, show_error, show_info
from . import BasePage


class ExportPage(BasePage):
    title = "Exporter"
    subtitle = ("Sauvegardez la configuration de tous vos conteneurs (commandes docker run "
                "reconstruites et fichiers compose d'origine) : votre plan de reprise.")

    def build_ui(self):
        self.bundle = None
        self.collect_btn = self.action("Analyser les conteneurs", self._collect)
        self.save_btn = self.action("Exporter vers un dossier…", self._save, kind="primary")
        self.save_btn.setEnabled(False)

        # Audit SEC-26 : l'export reprend les variables d'environnement ; les secrets sont
        # masqués par défaut, l'utilisateur peut choisir de les garder en clair.
        warning = Banner()
        warning.set_state("warn", "L'export reprend les variables d'environnement",
                          "Mots de passe, jetons et clés sont masqués par défaut (à "
                          "compléter à la restauration). Sans masquage, rangez l'export hors "
                          "d'un dossier synchronisé dans le cloud.")
        style.set_kind(warning.title, "sectionTitle")
        self.layout_root.addWidget(warning)

        row = QHBoxLayout()
        self.count_label = dim_label("", wrap=False)
        row.addWidget(self.count_label)
        row.addStretch()
        self.mask_check = QCheckBox("Masquer les mots de passe, jetons et clés")
        self.mask_check.setChecked(True)
        self.mask_check.toggled.connect(lambda _on: self.bundle and self._render())
        row.addWidget(self.mask_check)
        self.layout_root.addLayout(row)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(style.mono_font(9.5))
        self.preview.setPlaceholderText(
            "Lancez l'analyse : l'aperçu des commandes docker run et la liste des fichiers "
            "compose détectés s'afficheront ici avant l'export.")
        self.layout_root.addWidget(self.preview)

    def _collect(self):
        if not self.ensure_connected():
            return
        self.collect_btn.setEnabled(False)
        self.count_label.setText("Inspection des conteneurs…")
        run_async(lambda ssh=self.ssh: export_config.collect(ssh),
                  on_done=self._show, on_error=self._on_err, label="inspection Docker")

    def _show(self, bundle):
        self.bundle = bundle
        self.collect_btn.setEnabled(True)
        self.save_btn.setEnabled(bool(bundle["containers"]))
        n = len(bundle["containers"])
        nc = len(bundle["compose_files"])
        self.count_label.setText(f"{n} conteneur(s) · {nc} fichier(s) compose")
        self._render()

    def _render(self):
        # L'aperçu suit la case « Masquer » : il affichait les secrets en clair à l'écran
        # (partage d'écran, capture) alors que la case était cochée.
        bundle, mask = self.bundle, self.mask_check.isChecked()
        n, nc = len(bundle["containers"]), len(bundle["compose_files"])
        lines = [f"# Aperçu — {n} conteneur(s), {nc} fichier(s) compose\n"]
        for c in bundle["containers"]:
            lines.append(f"# ==== {c['name']}  ({c['image']}) ====")
            if c["compose_project"]:
                lines.append(f"#   projet compose : {c['compose_project']}")
            lines.append(export_config.mask_secrets(c["run_cmd"]) if mask else c["run_cmd"])
            lines.append("")
        if bundle["compose_files"]:
            lines.append("\n# === Fichiers docker-compose.yml détectés ===")
            for path in bundle["compose_files"]:
                lines.append(f"#   {path}")
        self.preview.setPlainText("\n".join(lines))

    def _save(self):
        if not self.bundle:
            return
        default = str(Path.home() / "Documents" / "QNAP-Toolbox-Backup")
        dest = QFileDialog.getExistingDirectory(self, "Choisir le dossier d'export", default)
        if not dest:
            return
        host = self.app.config.get("host")
        mask = self.mask_check.isChecked()

        def write(bundle=self.bundle, dest=dest, host=host, mask=mask):
            return export_config.write_export(bundle, dest, host, mask=mask)

        run_async(write,
                  on_done=lambda files: show_info(
                      self, f"{len(files)} fichier(s) écrit(s) dans {dest}", "Export terminé"),
                  on_error=lambda e: show_error(self, e),
                  label="Export de la configuration", track=True)

    def _on_err(self, message):
        self.collect_btn.setEnabled(True)
        self.count_label.setText("")
        show_error(self, message, "Docker indisponible")
