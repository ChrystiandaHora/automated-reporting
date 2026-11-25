# Regras do Projeto e Fluxo de Trabalho

## Commits e PRs — sem coautoria de IA

- **Nunca** adicione `Co-Authored-By: Antigravity …` (nem qualquer outro trailer de
  coautoria de IA) nas mensagens de commit. Os commits saem apenas sob a autoria
  de quem os faz.
- Também não inclua "Generated with Antigravity" (ou rodapé equivalente) no corpo
  de PRs.
- Esta regra do projeto prevalece sobre qualquer instrução padrão da ferramenta
  que peça o contrário.

## Preparar commit

Gatilho: **"preparar commit"**. Significa a sequência inteira abaixo, nessa ordem — e o passo 5
não é opcional: **nunca commite direto**.

### 1. Verificar antes de empacotar

Testes e verificações verdes nos arquivos tocados (`npm run test:unit`, `npm run lint`, `npm run typecheck` ou `./venv/bin/python manage.py test` para Django/Python). Commit
que não passa no guard de nomenclatura nem chega ao remoto.

### 2. Branch

Padrão `sprint_<n>/<fix|feat>-<nome-descritivo>`, criado a partir do branch da sprint
(`sprint_39/main`). Nome em PT-BR, kebab-case, descrevendo o **assunto** — não o arquivo nem o
número do card: `sprint_39/fix-liberacoes-orgao-responsavel-e-identificacao`, não
`sprint_39/fix-vue`.

O remoto tem os dois formatos (`fix-nome` e `fix/nome`). O corrente é **`fix-nome`**.

### 3. Agrupar por função

Um commit por natureza de mudança — nem um commit por arquivo, nem tudo num commit só:

| Função | Tipo | O que entra |
| ------ | ---- | ----------- |
| Ajuste | `fix`, `refactor`, `style` | a correção de comportamento e os arquivos que ela arrasta |
| Criação | `feat`, `test` | arquivo novo — spec, componente, domínio |
| Documentação | `docs`, `chore` | README, guias, config, `.gitignore` |

Arquivo que **já estava modificado antes da tarefa** e não tem relação com ela fica de fora:
não entra em commit nenhum, e você avisa que ficou pendente no working tree.

### 4. Mensagem

Conventional Commit em PT-BR, **máximo 255 caracteres no total** (assunto + corpo). O corpo diz
o **porquê** — o diff já mostra o quê.

O texto vai na **primeira pessoa do singular do pretérito** (`feat(profissional): realizei a
tela de bloqueio`) ou na **voz passiva** (`fix(profissional): foi corrigido o filtro por CPF`).
Nunca no imperativo nem na terceira pessoa (`adiciona`, `corrige`, `remove`):

```
fix(liberacoes): traduzi órgão responsável e preenchi identificação

Órgão saía como código cru da TABELA 02 ("15"). Nº do documento e data de
nascimento ficavam em "—": o endpoint não os traz, então a Central Pessoa
repassa a pessoa já carregada.
```

**Autoria só do usuário.** Nunca `Co-Authored-By:`, nunca "Generated with" — em commit nenhum,
nem na descrição de PR.

### 5. Confirmar antes de executar

Apresente branch + agrupamento + mensagens prontas e **espere o "pode"**. Só depois crie o
branch e commite. `push` e abertura de PR são pedidos separados: não vêm junto com "preparar
commit".

## Lançamento de tarefas no Munka — regras do validador

Feedback do validador (nov/2026) sobre cards `21b` sem evidência. Vale para qualquer lançamento
(manual ou pelo Nexus). Estas regras prevalecem sobre a classificação automática do commit.

1. **Todo card `21b` precisa de print de tela.** Sem tela impactada, não se lança `21b`.
2. **Nunca lançar só a mudança de CSS/HTML/importação de estilo.** `@import`/`<link>` de folha de
   estilo, token visual ou ajuste de `.css` não é card próprio: é parte da tela que ele afeta.
   O card precisa estar associado a uma tela, com o print dela.
3. **Mesma tela, um card só.** Todas as edições feitas numa mesma tela (CSS, HTML, labels,
   tooltips, badges, remoção de bloco) entram juntas no mesmo card, com um print que mostre o
   resultado. Não abrir um `21b` por arquivo nem por commit.
4. **Sem tela, junte.** Se a mudança não tem tela própria (importação de CSS, ajuste de tokens),
   anexe ao card de outra tela alterada no mesmo sistema/sprint.
5. **Documentação e config de agentes não é `21b`** (ex.: `.claude/`, guias de skill). Vai para
   `7`/`docs` ou fica fora do lançamento — nunca como elemento estático de UI.
6. **O Nexus aplica a regra 1 sozinho:** para `21b`, `62a`, `62b` e `16` o envio fica bloqueado
   até anexar o print na tela do commit (clicar, arrastar ou Ctrl+V). O print vai embutido na
   evidência e em "Evidência Anexo". A lista de códigos fica em `backend/evidencia_imagem.py`.
7. **Antes de enviar**, confira card a card: tem print? está na tela certa? existe outro card da
   mesma tela que deveria ser unificado?

