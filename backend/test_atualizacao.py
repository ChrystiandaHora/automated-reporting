import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import atualizacao


class AtualizacaoTest(unittest.TestCase):
    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        self.pasta = Path(temporaria.name)
        ambiente = mock.patch.dict(os.environ, {"NEXUS_UPDATE_DIR": temporaria.name})
        ambiente.start()
        self.addCleanup(ambiente.stop)

    def preparar(self, batida=None, **status):
        (self.pasta / "status.json").write_text(json.dumps({"behind_count": 1, "estado": "ocioso", **status}))
        (self.pasta / "heartbeat").write_text(str(batida or time.time()))
        return atualizacao.ler_status()

    def test_sem_servico(self):
        status = atualizacao.ler_status()
        self.assertFalse(status["atualizador_ativo"])
        self.assertEqual(atualizacao.motivo_recusa(status, 0)[0], 503)

    def test_heartbeat_velho_conta_como_parado(self):
        status = self.preparar(batida=time.time() - 120)
        self.assertEqual(atualizacao.motivo_recusa(status, 0)[0], 503)

    def test_recusas_409(self):
        self.assertEqual(atualizacao.motivo_recusa(self.preparar(behind_count=0), 0)[0], 409)
        self.assertEqual(atualizacao.motivo_recusa(self.preparar(bloqueio="outra branch"), 0), (409, "outra branch"))
        self.assertEqual(atualizacao.motivo_recusa(self.preparar(), 2)[0], 409)

    def test_aceita_e_marca_como_solicitado(self):
        self.assertIsNone(atualizacao.motivo_recusa(self.preparar(), 0))
        atualizacao.solicitar()
        status = atualizacao.ler_status()
        self.assertEqual(status["estado"], "solicitado")
        self.assertEqual(atualizacao.motivo_recusa(status, 0)[0], 409)


if __name__ == "__main__":
    unittest.main()
