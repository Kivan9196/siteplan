# frozen_string_literal: true

module SitePlanFastView
  IDLE = 0.28
  VIEW_TOOLS = [10508, 10525, 10509, 10523, 10520, 10526].freeze
  SHADOW = 'DisplayShadows'
  AO = 'AmbientOcclusion'

  class ViewEvents < Sketchup::ViewObserver
    def initialize(session)
      @session = session
    end
    def onViewChanged(view)
      @session.camera_changed(view)
    end
  end

  class ModelEvents < Sketchup::ModelObserver
    def initialize(session)
      @session = session
    end
    def onPreSaveModel(_model)
      @session.pause!
    end
    def onActivePathChanged(_model)
      @session.pause!
    end
    def onTransactionUndo(_model)
      @session.pause!
    end
    def onTransactionRedo(_model)
      @session.pause!
    end
    def onDeleteModel(_model)
      SitePlanFastView.detach(@session)
    end
  end

  class ToolEvents < Sketchup::ToolsObserver
    def initialize(session)
      @session = session
    end
    def onActiveToolChanged(_tools, _name, id)
      @session.tool_changed(id)
    end
  end

  class ShadowEvents < Sketchup::ShadowInfoObserver
    def initialize(session)
      @session = session
    end
    def onShadowInfoChanged(_options, _kind)
      @session.settings_changed
    end
  end

  class RenderEvents < Sketchup::RenderingOptionsObserver
    def initialize(session)
      @session = session
    end
    def onRenderingOptionsChanged(_options, _kind)
      @session.settings_changed
    end
  end

  class SceneEvents
    def initialize(session)
      @session = session
    end
    def frameChange(_from, destination, _progress)
      @session.scene_changed(destination)
    end
  end

  class AppEvents < Sketchup::AppObserver
    def onNewModel(model)
      SitePlanFastView.model_changed(model)
    end
    def onOpenModel(model)
      SitePlanFastView.model_changed(model)
    end
    def onActivateModel(model)
      SitePlanFastView.model_changed(model)
    end
    def onQuit
      SitePlanFastView.detach
    end
  end

  class Session
    attr_reader :model

    def initialize(model, enabled)
      @subscriptions = []
      @owned = []
      @model = model
      @view = model.active_view
      @tools = model.tools
      @pages = model.pages
      @page = @pages.selected_page
      @shadow = model.shadow_info
      @render = model.rendering_options
      @effects = [[@shadow, SHADOW]]
      @effects << [@render, AO] if @render.keys.include?(AO)
      @ignore_until = 0.0
      @tool = @tools.active_tool_id
      @enabled = enabled
      @view_events = ViewEvents.new(self)
      watch_view if @enabled
      subscribe(@model, ModelEvents.new(self))
      subscribe(@tools, ToolEvents.new(self))
      subscribe(@shadow, ShadowEvents.new(self))
      subscribe(@render, RenderEvents.new(self)) if @effects.length > 1
      @scene_subscription = Sketchup::Pages.add_frame_change_observer(SceneEvents.new(self))
    rescue StandardError
      close
      raise
    end

    def enabled?
      @enabled
    end
    def active?
      !@owned.empty?
    end

    def enabled=(enabled)
      return if @closed || enabled == @enabled

      @enabled = enabled
      if enabled
        watch_view
      else
        stop_watching_view
      end
    rescue StandardError => e
      fail_open(e)
    end

    def camera_changed(view)
      return unless @enabled && !@closed && !@writing && view == @view

      page = @pages.selected_page
      if page != @page
        @page = page
        scene_changed(page)
        return
      end
      previous = @camera
      @camera = snapshot(view)
      return if @camera == previous || clock < @ignore_until
      return unless VIEW_TOOLS.include?(@tool) || wheel_zoom?(previous, @camera)
      return unless @timer || effects_enabled?

      motion!
    rescue StandardError => e
      fail_open(e)
    end

    # The timer avoids changing rendering options inside the view observer.
    def motion!
      return unless @enabled && !@closed && clock >= @ignore_until

      @last_motion = clock
      return if @timer || !effects_enabled?

      schedule(0) do
        if usable?
          lighten
          wait_until_idle if active?
        else
          SitePlanFastView.detach(self)
        end
      end
    end

    def settings_changed
      return if @writing || !active?

      # A later explicit enable wins over our temporary disable.
      @owned.delete_if { |options, key| options[key] != false }
    end

    def tool_changed(id)
      was_navigating = VIEW_TOOLS.include?(@tool)
      @tool = id
      stop! if was_navigating && !VIEW_TOOLS.include?(id)
    end

    def pause!
      @ignore_until = clock + IDLE
      stop!
      @camera = snapshot(@view) if @enabled && usable?
    end

    def scene_changed(destination)
      if active? && destination&.valid? && destination.model == @model
        # These scene settings now belong to SketchUp's scene playback.
        @owned.reject! do |_, key|
          key == SHADOW ? destination.use_shadow_info? : destination.use_rendering_options?
        end
      end
      pause!
    end

    def stop!
      if @timer
        pending = @timer
        @timer = nil
        UI.stop_timer(pending)
      end
    ensure
      restore
    end

    def close
      return if @closed

      @enabled = false
      @closed = true
      begin
        stop!
      rescue StandardError => e
        warn("화면 탐색 종료 · #{e.message}")
      end
      remove_scene_observer
      @subscriptions.reverse_each do |subject, observer|
        subject.remove_observer(observer)
      rescue StandardError => e
        warn("화면 탐색 옵서버 해제 · #{e.message}")
      end
      @subscriptions.clear
    end

    private

    def watch_view
      @page = @pages.selected_page
      @camera = snapshot(@view)
      subscribe(@view, @view_events) unless @subscriptions.include?([@view, @view_events])
    end

    def stop_watching_view
      pause!
    ensure
      entry = [@view, @view_events]
      if @subscriptions.include?(entry) && @view.remove_observer(@view_events)
        @subscriptions.delete(entry)
      end
    end

    def effects_enabled?
      @effects.any? { |options, key| options[key] == true }
    end

    def subscribe(subject, observer)
      raise '옵서버 연결 실패' unless subject.add_observer(observer)

      @subscriptions << [subject, observer]
    end

    def remove_scene_observer
      return unless @scene_subscription

      Sketchup::Pages.remove_frame_change_observer(@scene_subscription)
      @scene_subscription = nil
    rescue StandardError => e
      warn("화면 탐색 장면 옵서버 해제 · #{e.message}")
    end

    def usable?
      @model.valid? && Sketchup.active_model == @model
    end
    def clock
      Process.clock_gettime(Process::CLOCK_MONOTONIC)
    end

    def snapshot(view)
      camera = view.camera
      perspective = camera.perspective?
      eye = camera.eye
      target = camera.target
      [eye.to_a, target.to_a, camera.up.to_a,
       perspective, perspective ? camera.fov : camera.height, eye.distance(target).to_f]
    end

    def wheel_zoom?(previous, current)
      return false unless previous && previous[3] == current[3]
      return false unless previous[2].zip(current[2]).all? { |a, b| (a - b).abs < 0.000001 }

      if current[3]
        # Native perspective wheel zoom changes the eye-to-target distance.
        previous[4] == current[4] && (previous[5] - current[5]).abs > 0.0001
      else
        (previous[4] - current[4]).abs > 0.0001
      end
    end

    def schedule(delay, &work)
      timer = UI.start_timer(delay, false) do
        next unless @timer == timer

        @timer = nil
        work.call
      rescue StandardError => e
        fail_open(e)
      end
      @timer = timer
    end

    def lighten
      return unless @enabled

      clean = !@model.modified?
      @writing = true
      @effects.each do |options, key|
        next unless options[key] == true

        @owned << [options, key]
        options[key] = false
      end
      return unless clean && @model.modified?

      raise '표시 설정 변경으로 모델 저장 상태가 바뀌었습니다.'
    ensure
      @writing = false
    end

    def wait_until_idle
      delay = @last_motion + IDLE - clock
      if delay > 0
        schedule(delay) do
          usable? ? wait_until_idle : SitePlanFastView.detach(self)
        end
      else
        restore
      end
    end

    def restore
      owned = @owned
      @owned = []
      return if owned.empty? || !@model.valid?

      @writing = true
      owned.each do |options, key|
        options[key] = true if options[key] == false
      rescue StandardError => e
        warn("화면 효과 복구 · #{key} · #{e.message}")
      end
    ensure
      @writing = false
    end

    def fail_open(error)
      @enabled = false
      stop_watching_view
      warn("화면 탐색 중지 · #{error.message}")
    end
  end

  class << self
    attr_reader :session

    def attach(model, enabled: true, menu: nil)
      return @session if @session&.model == model

      detach
      @session = Session.new(model, enabled)
      unless @app_events
        @app_events = AppEvents.new
        Sketchup.add_observer(@app_events)
      end
      add_menu(menu) if menu
      @session
    rescue StandardError
      detach
      raise
    end

    def detach(session = @session)
      return unless session && @session.equal?(session)

      @session = nil
      session.close
    end

    def model_changed(model)
      detach if @session && @session.model != model
    end

    private

    def add_menu(menu)
      return if @menu_added

      item = menu.add_item('빠른 화면 탐색') do
        current = @session
        current.enabled = !current.enabled? if current && current.model == Sketchup.active_model
      end
      menu.set_validation_proc(item) do
        current = @session
        if !current || current.model != Sketchup.active_model
          MF_GRAYED
        else
          current.enabled? ? MF_CHECKED : MF_UNCHECKED
        end
      end
      @menu_added = true
    end
  end
end
