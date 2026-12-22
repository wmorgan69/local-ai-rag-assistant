using System.Windows.Input;

namespace AvaloniaApp.ViewModels;

public sealed class RelayCommand : ICommand
{
    private readonly Func<Task>? _asyncAction;
    private readonly Func<bool>? _canExecute;
    private readonly Action? _action;

    public RelayCommand(Action action, Func<bool>? canExecute = null)
    {
        _action = action;
        _canExecute = canExecute;
    }

    public RelayCommand(Func<Task> asyncAction, Func<bool>? canExecute = null)
    {
        _asyncAction = asyncAction;
        _canExecute = canExecute;
    }

    public event EventHandler? CanExecuteChanged;
    public bool CanExecute(object? parameter) => _canExecute?.Invoke() ?? true;
    public async void Execute(object? parameter)
    {
        if (_asyncAction is not null)
        {
            await _asyncAction();
        }
        else
        {
            _action?.Invoke();
        }
    }
    public void RaiseCanExecuteChanged() => CanExecuteChanged?.Invoke(this, EventArgs.Empty);
}
