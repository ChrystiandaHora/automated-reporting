import axios from 'axios'

const http = axios.create({ baseURL: '/api' })

export interface CommitSummary {
  id: string
  data: string
  projeto: string
  autor: string
  mensagem: string
  importado_em: string
  data_autor?: string
  analisado: boolean
  atividades_total?: number
  atividades_enviadas?: number
  atividades_sem_print?: number
  hpa_total?: number
  hpa_enviado?: number
  diff_preview?: string
}

export interface Atividade {
  etapa: string
  titulo: string
  descricao: string
  categoria: string
  codigo_id: string
  hpa: number
  arquivos: string[]
  justificativa: string
  evidencia_html?: string
  is_media?: boolean
  complexidade?: string
  enviado?: boolean
  data_fim_missing?: boolean
  imagem_evidencia?: ImagemEvidencia | null
}

export interface ImagemEvidencia {
  arquivo: string | null
  nome_original?: string
  tamanho?: number
  anexada_em?: string
  enviada_em?: string
}

export interface Analise {
  commit_id: string
  complexidade_global: string
  atividades: Atividade[]
  analisado_em: string
  codigos_com_imagem?: string[]
}

export interface HistoricoItem {
  id: number
  commit_id: string
  titulo: string
  codigo: string
  hpa: number
  status: string
  tem_data_fim?: boolean
  enviado_em: string
  commit_data?: string
  commit_data_autor?: string
  commit_autor?: string
  commit_mensagem?: string
  task_id?: string
  task_url?: string
  status_munka?: string
  munka_atualizado_em?: string
}

export interface TarefaMesItem {
  id: number
  commit_id: string
  titulo: string
  codigo: string
  hpa: number
  status: string
  status_munka?: string
  munka_atualizado_em?: string
  task_id?: string
  task_url?: string
  tem_data_fim?: boolean
  enviado_em: string
  commit_data?: string
  commit_autor?: string
  commit_mensagem?: string
  pode_alterar: boolean
}

export interface TarefasMesResponse {
  mes: number
  ano: number
  total: number
  editaveis: number
  concluidas: number
  tarefas: TarefaMesItem[]
}

export interface AjusteTarefasPayload {
  historico_ids: number[]
  cargo?: string
  nivel?: string
  responsavel?: string
  produto?: string
  tipo?: string
  projeto?: string
  status?: string
  status_id?: string
}

export interface Config {
  gemini_api_key: string
  munka_user: string
  munka_pass: string
  gitlab_token: string
  gitlab_url: string
  munka_cargo: string
  munka_nivel: string
  munka_responsavel: string
  munka_produto: string
  munka_projeto: string
  munka_status_id: string
  munka_data_inicio?: string
  munka_data_fim?: string
  status: { gemini: boolean; munka: boolean; gitlab: boolean }
  concurrency?: {
    cpu_cores: number
    total_system_limit: number
    limit_per_queue: number
    dynamic_sharing?: boolean
    queues: {
      analises: number
      envios: number
    }
  }
}

export interface CommitUpdate {
  data?: string
  projeto?: string
  autor?: string
  mensagem?: string
}

export interface TaskResponse {
  task_id: string
  status: string
}

export interface TaskStatus {
  task_id: string
  status: 'PENDING' | 'STARTED' | 'PROGRESS' | 'SUCCESS' | 'FAILURE'
  result?: any
  error?: string
  meta?: any
}

export interface FilaItem {
  id: number
  tipo: 'analise' | 'envio' | 'verificacao' | 'ajuste'
  commit_id: string
  atividade_idx?: number
  modelo?: string
  status: 'pending' | 'running' | 'paused' | 'done' | 'error'
  task_id?: string
  resultado?: any
  criado_em: string
  concluido_em?: string
  commit_mensagem: string
  titulo_atividade?: string
}

export interface FilaLogItem {
  id: number
  fila_id: number
  tipo: 'analise' | 'envio'
  commit_id: string
  atividade_idx?: number
  tentativa: number
  status: 'done' | 'error' | 'retrying'
  logs: string[]
  criado_em: string
  commit_mensagem: string
  titulo_atividade?: string
}

export interface Novidade {
  hash: string
  data: string
  tipo: 'feat' | 'fix'
  escopo: string | null
  titulo: string
  corpo: string
  instalado: boolean
}

export interface ProjetoAtualizacao {
  atualizador_ativo: boolean
  has_update: boolean
  behind_count: number
  commit_local: string | null
  commit_remoto: string | null
  estado: 'ocioso' | 'solicitado' | 'atualizando' | 'erro'
  erro: string | null
  bloqueio: string | null
  falha_consulta: string | null
  novidades: Novidade[]
}

export interface ModelStatus {
  id: string
  name: string
  category: string
  rpm: number
  rpm_limit: number
  rpm_pct: number
  tpm: number
  tpm_limit: number
  tpm_pct: number
  rpd: number
  rpd_limit: number
  rpd_pct: number
  max_pct: number
  status: 'ok' | 'warning' | 'danger'
}

export interface CodeStat {
  count: number
  hpa: number
}

export interface MonthStat {
  codes: Record<string, CodeStat>
  total_tasks: number
  total_hpa: number
}

export interface GitAccount {
  id: number
  nome: string
  url: string
  token_mascarado: string
  padrao: boolean
  criado_em?: string
}

export interface CommitStatsResponse {
  months: string[]
  by_month: Record<string, MonthStat>
  totals: {
    codes: Record<string, CodeStat>
    total_tasks: number
    total_hpa: number
  }
}

export const api = {
  gitAccounts: {
    listar: () => http.get<GitAccount[]>('/git-accounts').then(r => r.data),
    criar: (payload: { nome: string; url: string; token: string; padrao?: boolean }) =>
      http.post<GitAccount>('/git-accounts', payload).then(r => r.data),
    atualizar: (id: number, payload: { nome?: string; url?: string; token?: string; padrao?: boolean }) =>
      http.put<GitAccount>(`/git-accounts/${id}`, payload).then(r => r.data),
    remover: (id: number) => http.delete(`/git-accounts/${id}`),
    testar: (id: number) =>
      http.post<{ ok: boolean; usuario: string; nome: string; email: string; mensagem: string }>(`/git-accounts/${id}/testar`).then(r => r.data),
  },
  commits: {
    listar: () => http.get<CommitSummary[]>('/commits').then(r => r.data),
    stats: () => http.get<CommitStatsResponse>('/commits/stats').then(r => r.data),
    obter: (sha: string) => http.get<any>(`/commits/${sha}`).then(r => r.data),
    verificarDataFim: (sha: string) =>
      http.get<{ commit_id: string; atividades: { titulo: string; codigo_id: string; enviado: boolean; has_data_fim: boolean; data_fim_missing: boolean }[] }>(`/commits/${sha}/check-data-fim`).then(r => r.data),
    importar: (payload: { gitlab_url?: string; token?: string; project_path?: string; commit_hash: string; git_account_id?: number }) =>
      http.post<{ id: string; ja_existia: boolean }>('/commits/importar', payload).then(r => r.data),
    atualizar: (sha: string, payload: CommitUpdate) =>
      http.patch(`/commits/${sha}`, payload).then(r => r.data),
    deletar: (sha: string) => http.delete(`/commits/${sha}`),
  },
  analise: {
    obter: (sha: string) => http.get<Analise>(`/commits/${sha}/analise`).then(r => r.data),
    analisar: (sha: string, forcar = false) =>
      http.post<Analise | TaskResponse>(`/commits/${sha}/analisar`, { forcar }).then(r => r.data),
    atualizar: (sha: string, atividades: Atividade[], complexidade_global?: string) =>
      http.put(`/commits/${sha}/atividades`, { atividades, complexidade_global }).then(r => r.data),
    previewEvidencia: (sha: string, atividade: Atividade, projeto?: string) =>
      http.post<{ html: string }>(`/commits/${sha}/preview-evidencia`, { atividade, projeto }).then(r => r.data),
  },
  imagemAtividade: {
    enviar: (sha: string, idx: number, data_base64: string, nome_original?: string) =>
      http.post<{ ok: boolean; imagem_evidencia: ImagemEvidencia }>(`/commits/${sha}/atividades/${idx}/imagem`, { data_base64, nome_original }).then(r => r.data),
    remover: (sha: string, idx: number) => http.delete(`/commits/${sha}/atividades/${idx}/imagem`).then(r => r.data),
    url: (sha: string, idx: number, versao = '') => `/api/commits/${sha}/atividades/${idx}/imagem${versao ? `?v=${encodeURIComponent(versao)}` : ''}`,
  },
  task: {
    status: (taskId: string) => http.get<TaskStatus>(`/task/${taskId}`).then(r => r.data),
  },
  enviar: (sha: string, payload: {
    atividade_idx: number
    cargo: string
    nivel: string
    responsavel: string
    produto: string
    projeto: string
    status_id: string
    headless: boolean
    gitlab_url?: string
  }) => http.post<{ ok: boolean; pulada_duplicada: boolean; mensagem: string }>(`/commits/${sha}/enviar`, payload).then(r => r.data),
  historico: {
    listar: () => http.get<HistoricoItem[]>('/historico').then(r => r.data),
    remover: (id: number) => http.delete(`/historico/${id}`).then(r => r.data),
  },
  config: {
    obter: () => http.get<Config>('/config').then(r => r.data),
    salvar: (payload: Partial<Config>) => http.post('/config', payload).then(r => r.data),
  },
  fila: {
    listar: () => http.get<FilaItem[]>('/fila').then(r => r.data),
    enfileirarAnalise: (payload: { commit_ids: string[]; modelo: string }) =>
      http.post<{ ok: boolean; job_ids: number[] }>('/fila/analise', payload).then(r => r.data),
    enfileirarEnvio: (payload: { commit_id: string; atividade_idx: number }) =>
      http.post<{ ok: boolean; job_id: number }>('/fila/envio', payload).then(r => r.data),
    enfileirarEnvioLote: (payload: { commit_ids: string[]; forcar_reenvio?: boolean }) =>
      http.post<{ ok: boolean; total_enfileirados: number; commits_processados: number; job_ids: number[]; pulados_sem_imagem?: { commit: string; codigo: string; titulo: string }[] }>('/fila/envio-lote', payload).then(r => r.data),
    remover: (id: number) => http.delete(`/fila/${id}`).then(r => r.data),
    marcarNotificacoesLidas: (job_ids: number[]) =>
      http.post<{ ok: boolean; marcadas: number }>('/fila/notificacoes/lidas', { job_ids }).then(r => r.data),
    limparMesesAnteriores: () =>
      http.post<{ ok: boolean; removidos: number; message: string }>('/fila/limpar-meses-anteriores').then(r => r.data),
    cancelar: (id: number) => http.post<{ ok: boolean; message: string }>(`/fila/${id}/cancel`).then(r => r.data),
    verificar: (id: number) => http.post<any>(`/fila/${id}/verificar`).then(r => r.data),
    corrigir: (id: number) => http.post<any>(`/fila/${id}/corrigir`).then(r => r.data),
    pausar: (payload: { job_ids?: number[]; commit_id?: string } = {}) =>
      http.post<{ ok: boolean; pausados: number; message: string }>('/fila/pausar', payload).then(r => r.data),
    retomar: (payload: { job_ids?: number[]; commit_id?: string } = {}) =>
      http.post<{ ok: boolean; retomados: number; message: string }>('/fila/retomar', payload).then(r => r.data),
    retryFailed: (commitId?: string) =>
      http.post<{ ok: boolean; re_enqueued: number; message: string }>('/fila/retry-failed', null, { params: commitId ? { commit_id: commitId } : {} }).then(r => r.data),
  },
  filaLogs: {
    listar: () => http.get<FilaLogItem[]>('/fila-logs').then(r => r.data),
    remover: (id: number) => http.delete(`/fila-logs/${id}`),
    removerMultiplos: (ids: number[]) => http.post<{ ok: boolean; removed: number }>('/fila-logs/delete-multiple', { ids }).then(r => r.data),
  },
  projeto: {
    verificarAtualizacao: () => http.get<ProjetoAtualizacao>('/projeto/atualizacao').then(r => r.data),
    atualizar: () => http.post<{ ok: boolean }>('/projeto/atualizacao').then(r => r.data),
  },
  modelos: {
    limits: () => http.get<ModelStatus[]>('/modelos/limits').then(r => r.data),
    atualizarLimits: (modelId: string, limits: { rpm_limit?: number; tpm_limit?: number; rpd_limit?: number }) =>
      http.put<{ ok: boolean }>(`/modelos/limits/${modelId}`, limits).then(r => r.data),
    testCall: (modelId: string) =>
      http.post<{ ok: boolean; metrics: any }>('/modelos/test-call', { model_id: modelId }).then(r => r.data),
    reset: () => http.post<{ ok: boolean }>('/modelos/reset').then(r => r.data),
  },
  backup: {
    criar: () => http.post<any>('/backup/criar').then(r => r.data),
    listar: () => http.get<any>('/backup/listar').then(r => r.data),
  },
  tarefasMes: {
    listar: (mes?: number, ano?: number) =>
      http.get<TarefasMesResponse>('/tarefas-mes', { params: { mes, ano } }).then(r => r.data),
    sincronizar: () =>
      http.post<{ ok: boolean; job_id: number; message: string }>('/tarefas-mes/sincronizar').then(r => r.data),
    ajustar: (payload: AjusteTarefasPayload) =>
      http.post<{ ok: boolean; job_id: number; total_enfileiradas: number; total_ignoradas: number; message: string }>('/tarefas-mes/ajustar', payload).then(r => r.data),
  },
  pingMunka: () => http.get<{ ok: boolean; mensagem: string; munka_url: string }>('/ping-munka').then(r => r.data),
}


