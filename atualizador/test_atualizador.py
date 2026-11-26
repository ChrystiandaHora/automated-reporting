import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from atualizador import Atualizador


def git(pasta, *args):
    return subprocess.run(["git", *args], cwd=pasta, check=True, capture_output=True, text=True).stdout.strip()


def commit(pasta, assunto, arquivo="app.txt", corpo=""):
    (pasta / arquivo).write_text(assunto)
    git(pasta, "add", arquivo)
    git(pasta, "commit", "-q", "-m", assunto, *(["-m", corpo] if corpo else []))


class AtualizadorTest(unittest.TestCase):
    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        raiz = Path(temporaria.name)
        self.origem = raiz / "origem"
        self.origem.mkdir()
        git(self.origem, "init", "-q", "-b", "main")
        self._identificar(self.origem)
        commit(self.origem, "feat: versão inicial")
        self.local = raiz / "local"
        git(raiz, "clone", "-q", str(self.origem), str(self.local))
        self._identificar(self.local)
        (self.local / ".nexus-update").mkdir()
        self.atualizador = Atualizador(self.local, "dev")

    def _identificar(self, pasta):
        git(pasta, "config", "user.email", "teste@exemplo.invalid")
        git(pasta, "config", "user.name", "Teste")

    def status(self):
        return json.loads((self.local / ".nexus-update" / "status.json").read_text())

    def test_detecta_commit_novo_e_filtra_novidades(self):
        commit(self.origem, "docs: guia")
        commit(self.origem, "fix(fila): foi corrigido o status", corpo="Ficava preso.\nCo-Authored-By: X <x@y>")
        self.atualizador.coletar()
        status = self.status()
        self.assertEqual(status["behind_count"], 2)
        self.assertIsNone(status["bloqueio"])
        novidades = status["novidades"]
        self.assertEqual([n["tipo"] for n in novidades], ["fix", "feat"])
        self.assertEqual(novidades[0]["escopo"], "fila")
        self.assertEqual(novidades[0]["corpo"], "Ficava preso.")
        self.assertEqual([n["instalado"] for n in novidades], [False, True])

    def test_atualiza_por_fast_forward(self):
        commit(self.origem, "feat: tela nova")
        (self.local / ".nexus-update" / "pedido.json").write_text("{}")
        self.assertTrue(self.atualizador.atualizar())
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), git(self.origem, "rev-parse", "HEAD"))
        self.assertEqual(self.status()["estado"], "ocioso")
        self.assertFalse((self.local / ".nexus-update" / "pedido.json").exists())

    def test_bloqueia_com_alteracao_local(self):
        commit(self.origem, "feat: tela nova")
        (self.local / "app.txt").write_text("edição local")
        antes = git(self.local, "rev-parse", "HEAD")
        self.assertFalse(self.atualizador.atualizar())
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), antes)
        self.assertEqual((self.local / "app.txt").read_text(), "edição local")
        self.assertIn("não commitadas", self.status()["erro"])

    def test_bloqueia_em_outra_branch(self):
        commit(self.origem, "feat: tela nova")
        git(self.local, "checkout", "-q", "-b", "outra")
        self.atualizador.coletar()
        self.assertIn("'outra'", self.status()["bloqueio"])
        self.assertFalse(self.atualizador.atualizar())

    def test_reverte_quando_a_aplicacao_falha(self):
        commit(self.origem, "feat: tela nova")
        antes = git(self.local, "rev-parse", "HEAD")

        def falhar(_anterior):
            raise RuntimeError("build quebrado")

        self.atualizador.aplicar = falhar
        self.assertFalse(self.atualizador.atualizar())
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), antes)
        status = self.status()
        self.assertEqual((status["estado"], status["behind_count"]), ("erro", 1))
        self.assertIn("build quebrado", status["erro"])


if __name__ == "__main__":
    unittest.main()
