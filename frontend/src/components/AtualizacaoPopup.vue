<template>
  <section
    v-if="store.mostrarAviso && store.status"
    class="flex flex-col gap-3 border-2 border-primary bg-card px-5 py-4 text-[0.85rem] text-foreground shadow-solid-primary"
    aria-labelledby="atualizacao-titulo"
  >
    <h2 id="atualizacao-titulo" class="flex items-center gap-2 text-[0.95rem] font-extrabold">
      <i class="fa-solid fa-circle-up text-primary" aria-hidden="true"></i>
      {{ store.atualizando ? 'Atualizando o Nexus…' : 'Nova atualização disponível' }}
    </h2>
    <p v-if="store.atualizando" class="leading-[1.4] text-muted-foreground">
      O sistema pode ficar indisponível por alguns minutos. A página recarrega sozinha ao terminar.
    </p>
    <template v-else>
      <p class="leading-[1.4] text-muted-foreground">
        {{ store.status.behind_count === 1 ? 'Há 1 commit novo' : `Há ${store.status.behind_count} commits novos` }} na branch main.
      </p>
      <StateMessage v-if="store.status.bloqueio" type="error">{{ store.status.bloqueio }}</StateMessage>
      <StateMessage v-else-if="store.status.erro" type="error">
        <span class="line-clamp-4 break-words">A atualização falhou: {{ store.status.erro }}</span>
      </StateMessage>
      <StateMessage v-if="!store.status.atualizador_ativo" type="error">O serviço de atualização está parado.</StateMessage>
      <div class="flex justify-end gap-2">
        <BaseButton size="sm" @click="store.adiar()">Mais tarde</BaseButton>
        <BaseButton
          size="sm"
          variant="primary"
          :disabled="!store.status.atualizador_ativo || !!store.status.bloqueio"
          @click="store.atualizarAgora()"
        >Atualizar agora</BaseButton>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { useAtualizacaoStore } from '../stores/atualizacao'
import BaseButton from './ui/BaseButton.vue'
import StateMessage from './ui/StateMessage.vue'

const store = useAtualizacaoStore()
</script>
